"""The chat and the embedding model a memory service uses, chosen by the server owner.

The choice is a row in the space that owns the connection, so row-level security covers it and what
it costs is recorded there. The relay (drover.memory.relay) has no tenant: one sys function names
the space of the newest choice, and everything else is read under that space's policies.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.agents.completion import Completion, Role, complete
from drover.agents.events import UsageRecorded
from drover.audit import record
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.limits import Selection
from drover.models.catalog import project
from drover.models.connections import uses_sign_in
from drover.models.discovery import provider_config
from drover.models.embeddings import EmbeddingBatch, EmbeddingService
from drover.policy import Policy
from drover.providers import (
    ProviderClientFactory,
    ProviderConfig,
    ProviderError,
    openai_api_efforts,
)
from drover.providers.embeddings import NO_EMBEDDER
from drover.providers.failures import ProviderFailure, single_attempt
from drover.vault import Vault

type Use = Literal["chat", "embedding"]
USES: Final[tuple[Use, ...]] = ("chat", "embedding")
NOTHING_CHOSEN: Final = "No memory model is chosen. The server owner can choose one in Settings."
# One short text, to learn how many numbers the model answers with.
_PROBE = "memory"
# The most a chat answer may take. The test call asks for as much, so a model that refuses it is
# found when it is chosen.
MAX_OUTPUT_TOKENS: Final = 8000
_TEST_SECONDS: Final = 60.0
_TEST: Final[tuple[tuple[Role, str], ...]] = (
    ("user", 'Answer with this JSON object: {"ok": true}'),
)
_JSON_ONLY = "Answer with one JSON object and nothing else."
# Picking out facts needs no thinking, and thinking is paid for and takes room from the answer.
_LEAST_THINKING: Final = ("none", "low")


class ModelUnavailable(Exception):
    """Memory cannot use a model now. The message is a fixed sentence with nothing of a provider's."""


@dataclass(frozen=True, slots=True)
class Chosen:
    space: UUID
    user: UUID
    """Who chose it, and whose context the space is read in."""

    connection: UUID
    kind: str
    model: str
    dimensions: int | None
    effort: str | None
    """How much the chat model thinks. None leaves it to the provider."""

    config: ProviderConfig = field(repr=False)
    price: Selection


async def _newest(pool: DatabasePool) -> dict[str, tuple[UUID, UUID]]:
    """The space and the chooser of the newest choice for each use."""
    async with TenantScope(pool.raw_pool, TenantContext(None, None)).begin() as work:
        rows = await work.connection.fetch("SELECT * FROM sys.memory_model_spaces()")
        await work.commit()
    return {row["use"]: (row["space_id"], row["user_id"]) for row in rows}


async def models_chosen(pool: DatabasePool) -> bool:
    """Whether a memory service has both models to ask."""
    newest = await _newest(pool)
    for use in USES:
        if use not in newest:
            return False
        space, user = newest[use]
        async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
            if not await work.connection.fetchval(
                """SELECT EXISTS(SELECT FROM memory_models
                    WHERE space_id=$1 AND use=$2 AND model_connection_id IS NOT NULL)""",
                space,
                use,
            ):
                return False
    return True


async def _administers(work: TenantWork, space: UUID, user: UUID) -> bool:
    return bool(
        await work.connection.fetchval(
            """SELECT true FROM memberships
                WHERE space_id=$1 AND user_id=$2 AND role IN ('owner','admin')""",
            space,
            user,
        )
    )


async def load_chosen(pool: DatabasePool, vault: Vault | None, policy: Policy, use: Use) -> Chosen:
    """What a call by the memory service uses. Read again for each call, so a removed connection
    or a person who no longer administers the space stops it at once."""
    where = (await _newest(pool)).get(use)
    if where is None:
        raise ModelUnavailable(NOTHING_CHOSEN)
    space, user = where
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        db = work.connection
        choice = await db.fetchrow(
            "SELECT * FROM memory_models WHERE space_id=$1 AND use=$2", space, use
        )
        if choice is None or choice["model_connection_id"] is None:
            raise ModelUnavailable(NOTHING_CHOSEN)
        if not await _administers(work, space, user):
            raise ModelUnavailable(NOTHING_CHOSEN)
        row = await db.fetchrow(
            "SELECT * FROM model_connections WHERE id=$1", choice["model_connection_id"]
        )
        if row is None:
            raise ModelUnavailable(NOTHING_CHOSEN)
        try:
            config = await provider_config(work, space, row, vault, choice["model"], policy)
        except (ProviderError, ValueError):
            raise ModelUnavailable("The connection chosen for memory cannot be used.") from None
        price = await _price(work, row["id"], choice["model"])
    return Chosen(
        space,
        user,
        row["id"],
        row["kind"],
        choice["model"],
        choice["dimensions"],
        choice["reasoning_effort"],
        config,
        price,
    )


async def _price(work: TenantWork, connection: UUID, model: str) -> Selection:
    entry = await work.connection.fetchrow(
        "SELECT * FROM model_catalog WHERE model_connection_id=$1 AND model=$2", connection, model
    )
    price = project(entry)["price"] if entry else None
    return Selection.create(connection, model, price if isinstance(price, dict) else {})


async def ask(
    chosen: Chosen, messages: Sequence[tuple[Role, str]], max_tokens: int, *, json_object: bool
) -> Completion:
    # This provider has no JSON-only reply without a schema, so it is asked for in words.
    in_words = json_object and chosen.kind == "anthropic"
    if in_words:
        messages = [*messages, ("system", _JSON_ONLY)]
    async with ProviderClientFactory.create(chosen.config) as client:
        return await complete(
            client,
            messages,
            max_tokens,
            json_object=json_object and not in_words,
            effort=chosen.effort,
        )


async def record_usage(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    connection: UUID,
    model: str,
    tokens: tuple[int, int, int],
    cost: Decimal | None,
    currency: str,
) -> None:
    """One row for one call, in the space that owns the connection: no bot, no run, no person and
    none of the text. The connection may have gone while the provider answered."""
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        await work.connection.execute(
            """INSERT INTO usage_records(id,space_id,model_connection_id,model,input_tokens,
                   output_tokens,cached_tokens,cost,currency,purpose)
               VALUES($1,$2,(SELECT id FROM model_connections WHERE id=$3),$4,$5,$6,$7,$8,$9,
                      'memory')""",
            uuid4(),
            space,
            connection,
            model,
            *tokens,
            cost,
            currency,
        )
        await work.commit()


async def record_chat(
    pool: DatabasePool, chosen: Chosen, inputs: int, outputs: int, cached: int
) -> None:
    await record_usage(
        pool,
        chosen.space,
        chosen.user,
        chosen.connection,
        chosen.model,
        (inputs, outputs, cached),
        chosen.price.cost(UsageRecorded(inputs, outputs, cached, 0)),
        chosen.price.currency,
    )


async def record_embedding(
    pool: DatabasePool, space: UUID, user: UUID, connection: UUID, model: str, batch: EmbeddingBatch
) -> None:
    await record_usage(
        pool,
        space,
        user,
        connection,
        model,
        (batch.input_tokens or 0, 0, 0),
        batch.cost,
        batch.currency,
    )


class MemoryModelChoice(BaseModel):
    spaceId: UUID
    connectionId: UUID
    model: str
    confirm: bool = False
    """The person agreed that what the memory service recalls is built again."""


class MemoryModel(BaseModel):
    spaceId: UUID
    spaceName: str | None
    """Null, as the connection is, when the server owner no longer administers the space."""

    connectionId: UUID | None
    """Null too once the connection was removed or the choice was turned off."""

    connectionName: str | None
    model: str
    dimensions: int | None
    ready: bool


class MemoryModels(BaseModel):
    listening: bool
    """This server has an address of its own for the memory service to call."""

    chat: MemoryModel | None
    embedding: MemoryModel | None


def memory_model_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault | None,
    policy: Policy,
    embeddings: EmbeddingService,
    *,
    listening: bool,
) -> APIRouter:
    router = APIRouter(prefix="/api/memory-models")

    async def owner(request: Request) -> UUID:
        """The server owner. Everyone else, and a deployment without the service, gets a 404."""
        identity = await auth.require(request)
        if policy.enabled("AllowMemoryService"):
            scope = TenantScope(pool.raw_pool, TenantContext(None, identity.user_id))
            async with scope.begin() as work:
                if await work.connection.fetchval("SELECT sys.is_server_owner()"):
                    return identity.user_id
        raise Problem(404)

    async def view(user: UUID) -> MemoryModels:
        newest = await _newest(pool)
        found: dict[str, MemoryModel | None] = {}
        for use in USES:
            found[use] = await _view(pool, newest[use][0], user, use) if use in newest else None
        return MemoryModels(listening=listening, chat=found["chat"], embedding=found["embedding"])

    @router.get("")
    async def current(request: Request) -> MemoryModels:
        return await view(await owner(request))

    @router.put("/{use}")
    async def choose(request: Request, use: str, body: MemoryModelChoice) -> MemoryModels:
        user = await owner(request)
        use = _use(use)
        model = body.model.strip()
        if not model or len(model) > 200 or not model.isprintable():
            raise Problem(400, "Choose a model with a name of up to 200 characters.")
        space, connection = body.spaceId, body.connectionId
        if not space.int:
            raise Problem(404)
        async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
            if not await _administers(work, space, user):
                raise Problem(404)
            row = await work.connection.fetchrow(
                "SELECT * FROM model_connections WHERE id=$1", connection
            )
            if row is None:
                raise Problem(404, "This model connection is no longer available.")
            config = await _usable(work, space, row, vault, model, policy)
            price = await _price(work, connection, model)
        previous = (await _newest(pool)).get(use)
        before = await _row(pool, previous[0], user, use) if previous else None
        dimensions = effort = None
        if use == "embedding":
            if row["kind"] not in embeddings.embedders:
                raise Problem(400, NO_EMBEDDER)
            if before and before["model"] != model and not body.confirm:
                raise Problem(409, _rebuild(before["model"]))
            dimensions = await _measure(embeddings, pool, space, user, connection, model)
            if before and before["dimensions"] != dimensions and not body.confirm:
                raise Problem(409, _rebuild(before["model"]))
        else:
            effort = await _least_thinking(
                pool,
                Chosen(space, user, connection, row["kind"], model, None, None, config, price),
            )
        await _store(pool, space, user, use, connection, model, dimensions, effort)
        if previous and previous[0] != space:
            # The newest choice is the one in use, so this only takes away what no longer counts.
            async with TenantScope(pool.raw_pool, TenantContext(previous[0], user)).begin() as work:
                await work.connection.execute("DELETE FROM memory_models WHERE use=$1", use)
                await work.commit()
        return await view(user)

    @router.delete("/{use}", status_code=204)
    async def turn_off(request: Request, use: str) -> None:
        user = await owner(request)
        use = _use(use)
        where = (await _newest(pool)).get(use)
        if where is None:
            return
        async with TenantScope(pool.raw_pool, TenantContext(where[0], user)).begin() as work:
            # The model and its size stay: the memory service still holds vectors of that size.
            row = await work.connection.fetchrow(
                """UPDATE memory_models m SET model_connection_id=NULL FROM memory_models old
                    WHERE m.use=$1 AND m.model_connection_id IS NOT NULL
                      AND old.space_id=m.space_id AND old.use=m.use
                RETURNING old.model_connection_id AS connection, m.model""",
                use,
            )
            if row is not None:
                await record(
                    work.connection,
                    where[0],
                    user,
                    "model.memory_turned_off",
                    "model_connection",
                    row["connection"],
                    before={"model": row["model"]},
                    after={},
                    about={"use": use},
                )
            await work.commit()

    return router


def _use(value: str) -> Use:
    """Read after the sign-in, so a stranger is answered 401 whatever the address says."""
    for use in USES:
        if value == use:
            return use
    raise Problem(404)


def _rebuild(model: str) -> str:
    return (
        f"Memory uses {model} now. If you change it, everything it remembers has to be "
        "processed again with the new model."
    )


async def _usable(
    work: TenantWork,
    space: UUID,
    row: asyncpg.Record,
    vault: Vault | None,
    model: str,
    policy: Policy,
) -> ProviderConfig:
    if uses_sign_in(row):
        raise Problem(
            400, "A plan sign-in belongs to one person. Choose a connection with an API key."
        )
    try:
        return await provider_config(work, space, row, vault, model, policy)
    except (ProviderError, ValueError):
        raise Problem(400, "This connection cannot be used now. Check it first.") from None


async def _measure(
    embeddings: EmbeddingService,
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    connection: UUID,
    model: str,
) -> int:
    """The length of the model's vectors, from one short call with no transaction open."""
    try:
        batch = await embeddings.embed(space, user, connection, model, [_PROBE])
    except ProviderError:
        raise Problem(400, "This model did not answer with an embedding. Check its name.") from None
    await record_embedding(pool, space, user, connection, model, batch)
    return batch.dimensions


async def _least_thinking(pool: DatabasePool, chosen: Chosen) -> str | None:
    """The least thinking the model accepts, from a short call for each level it refuses. A model
    list does not say it, and some models refuse to answer without any thinking."""
    config = chosen.config
    # These models are never asked for a level outside their list: the client sends another instead.
    listed = openai_api_efforts(chosen.model) if config.openai_api else ()
    levels: list[str | None] = [
        level
        for level in _LEAST_THINKING
        # Anthropic's models think only when they are asked to.
        if chosen.kind != "anthropic" and (not listed or level in listed)
    ]
    # The client of this provider drops a refused level and asks again, which would hide the refusal.
    token = single_attempt.set(config.openai_api)
    try:
        async with asyncio.timeout(_TEST_SECONDS):
            for level in [*levels, None]:
                try:
                    result = await ask(
                        replace(chosen, effort=level), _TEST, MAX_OUTPUT_TOKENS, json_object=True
                    )
                except ProviderFailure as failure:
                    if level is None or failure.kind != "rejected":
                        raise
                    continue
                answer = result.answer
                await record_chat(
                    pool, chosen, answer.input_tokens, answer.output_tokens, answer.cached_tokens
                )
                return level
    except (ProviderError, TimeoutError):
        pass
    finally:
        single_attempt.reset(token)
    raise Problem(
        400, "This model did not answer a short test. Check its name, or try again in a moment."
    )


async def _row(pool: DatabasePool, space: UUID, user: UUID, use: Use) -> asyncpg.Record | None:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        return await work.connection.fetchrow(
            "SELECT model,dimensions FROM memory_models WHERE space_id=$1 AND use=$2", space, use
        )


async def _store(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    use: Use,
    connection: UUID,
    model: str,
    dimensions: int | None,
    effort: str | None,
) -> None:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        db = work.connection
        old = await db.fetchrow(
            """SELECT model_connection_id,model,dimensions FROM memory_models
                WHERE space_id=$1 AND use=$2 FOR UPDATE""",
            space,
            use,
        )
        try:
            await db.execute(
                """INSERT INTO memory_models(space_id,use,model_connection_id,model,dimensions,
                       chosen_by_user_id,reasoning_effort,chosen_at)
                   VALUES($1,$2,$3,$4,$5,$6,$7,clock_timestamp())
                   ON CONFLICT (space_id,use) DO UPDATE SET
                       model_connection_id=EXCLUDED.model_connection_id,model=EXCLUDED.model,
                       dimensions=EXCLUDED.dimensions,
                       reasoning_effort=EXCLUDED.reasoning_effort,
                       chosen_by_user_id=EXCLUDED.chosen_by_user_id,chosen_at=EXCLUDED.chosen_at""",
                space,
                use,
                connection,
                model,
                dimensions,
                user,
                effort,
            )
        except asyncpg.ForeignKeyViolationError as error:
            raise Problem(404, "This model connection is no longer available.") from error
        await record(
            db,
            space,
            user,
            "model.memory_chosen",
            "model_connection",
            connection,
            before=_audited(old),
            after={
                "model_connection_id": str(connection),
                "model": model,
                "dimensions": dimensions,
            },
            about={"use": use},
        )
        await work.commit()


def _audited(row: asyncpg.Record | None) -> dict[str, object] | None:
    if row is None:
        return None
    connection = row["model_connection_id"]
    return {
        "model_connection_id": str(connection) if connection else None,
        "model": row["model"],
        "dimensions": row["dimensions"],
    }


async def _view(pool: DatabasePool, space: UUID, user: UUID, use: Use) -> MemoryModel | None:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        row = await work.connection.fetchrow(
            """SELECT m.*,s.name AS space_name,c.name AS connection_name,c.status
                 FROM memory_models m JOIN spaces s ON s.id=m.space_id
                 LEFT JOIN model_connections c
                   ON c.space_id=m.space_id AND c.id=m.model_connection_id
                WHERE m.space_id=$1 AND m.use=$2""",
            space,
            use,
        )
        if row is None:
            return None
        administers = await _administers(work, space, user)
    return MemoryModel(
        spaceId=space,
        spaceName=row["space_name"] if administers else None,
        connectionId=row["model_connection_id"] if administers else None,
        connectionName=row["connection_name"] if administers else None,
        model=row["model"],
        dimensions=row["dimensions"],
        ready=administers
        and row["model_connection_id"] is not None
        and row["status"] != "disabled",
    )
