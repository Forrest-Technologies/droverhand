"""Original built-in tool metadata. Registration alone conveys no execution rights."""

from functools import lru_cache
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, TypeAdapter

from drover.data import TenantWork


class Builtin(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    name: str
    title: str
    description: str
    inputSchema: dict[str, object]
    definitionHash: str
    alwaysAsks: bool
    isIdempotent: bool
    holdsForAPerson: bool
    risk: str
    sensitivity: str
    defaultAllow: bool
    topAsk: bool


@lru_cache(maxsize=2)
def builtins(*, boards: bool = False) -> tuple[Builtin, ...]:
    payload = Path(__file__).with_name("tools.json").read_bytes()
    tools = TypeAdapter(list[Builtin]).validate_json(payload)
    return tuple(t for t in tools if boards or not t.name.startswith("board."))


def model_name(name: str) -> str:
    """BuiltinTool.ModelName: the name a model is given for a built-in, its dots made underscores."""
    return name.replace(".", "_")


@lru_cache(maxsize=1)
def _catalog_names() -> dict[str, str]:
    # The sandbox's built-ins are listed apart (they exist only while a provider runs them), and
    # that module reads this one.
    from drover.sandboxes.tools import ALL_SANDBOX_NAMES

    known = [t.name for t in builtins(boards=True)] + list(ALL_SANDBOX_NAMES)
    names = {name: name for name in known}
    names.update({model_name(name): name for name in known})
    return names


def catalog_name(stored: str) -> str:
    """The catalog name of a built-in from either name a ``tool_calls`` row may hold for it.

    .NET writes the name the model was given (``computer_ask_secret``) and reads either form
    (ComputerTools.IsAskSecret), since rows of other versions hold the catalog name. A name that
    is no built-in's (a tool server's tool, ``bot_mention``) comes back as it is.
    """
    return _catalog_names().get(stored, stored)


def stored_names(*names: str) -> list[str]:
    """Every name a ``tool_calls`` row may hold for these built-ins: each catalog name and the
    name the model was given, for SQL that filters rows by tool name."""
    found = dict.fromkeys(names)
    found.update(dict.fromkeys(model_name(name) for name in names))
    return list(found)


async def seed_tools(work: TenantWork, space: UUID) -> None:
    """Only called inside the creating transaction of a brand new space."""
    import json

    await work.connection.executemany(
        """INSERT INTO tools(id, space_id, source_kind, name, title, description, input_schema,
                definition_hash, sensitivity, state, first_seen_at, last_seen_at)
           VALUES ($1, $2, 'builtin', $3, $4, $5, $6, $7, $8, 'available', now(), now())""",
        [
            (
                uuid4(),
                space,
                t.name,
                t.title,
                t.description,
                json.dumps(t.inputSchema),
                t.definitionHash,
                t.sensitivity.lower(),
            )
            for t in builtins()
        ],
    )


# ToolCatalog.IsBuiltinsCurrent: the definition hash covers the name, description and schema, so the
# check sends only names, hashes, titles and sensitivities. It reads, and never writes or locks.
_STALE_BUILTIN = """
SELECT EXISTS(
  SELECT 1 FROM unnest($2::text[],$3::text[],$4::text[],$5::text[]) b(name,hash,title,sensitivity)
    LEFT JOIN tools t ON t.space_id=$1 AND t.tool_connection_id IS NULL AND t.name=b.name
                     AND t.source_kind='builtin'
   WHERE t.id IS NULL OR t.definition_hash IS DISTINCT FROM b.hash
      OR t.title IS DISTINCT FROM b.title OR t.sensitivity IS DISTINCT FROM b.sensitivity
      OR t.state<>'available')
"""

# ToolCatalog.EnsureBuiltins as one set-based statement: the stale rows are added or refreshed, and
# a built-in that is new to the space and granted to new bots is granted to the space's bots.
_SYNC_BUILTINS = """
WITH b(name,title,description,input_schema,hash,sensitivity,backfill,backfill_ask) AS (
       SELECT * FROM unnest($2::text[],$3::text[],$4::text[],$5::jsonb[],$6::text[],$7::text[],
                            $8::bool[],$9::bool[])),
     stale AS (
       SELECT b.* FROM b
         LEFT JOIN tools t ON t.space_id=$1 AND t.tool_connection_id IS NULL AND t.name=b.name
                          AND t.source_kind='builtin'
        WHERE t.id IS NULL OR t.definition_hash IS DISTINCT FROM b.hash
           OR t.title IS DISTINCT FROM b.title OR t.sensitivity IS DISTINCT FROM b.sensitivity OR t.state<>'available'),
     saved AS (
       INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
                         definition_hash,sensitivity,state,first_seen_at,last_seen_at)
       SELECT gen_random_uuid(),$1,'builtin',name,title,description,input_schema,hash,sensitivity,
              'available',now(),now() FROM stale
       ON CONFLICT(space_id,tool_connection_id,name) DO UPDATE
          SET title=EXCLUDED.title,description=EXCLUDED.description,
              input_schema=EXCLUDED.input_schema,definition_hash=EXCLUDED.definition_hash,
              sensitivity=EXCLUDED.sensitivity,state='available',last_seen_at=now()
       RETURNING id,name,xmax=0 AS added),
     granted AS (
       INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
       SELECT $1,o.id,saved.id,CASE WHEN b.backfill THEN 'allow' ELSE 'ask' END,'current'
         FROM saved JOIN b ON b.name=saved.name AND (b.backfill OR b.backfill_ask) CROSS JOIN bots o
        WHERE saved.added AND o.space_id=$1 AND NOT o.is_chat_host
       ON CONFLICT DO NOTHING RETURNING 1)
SELECT count(*) FROM saved
"""


@lru_cache(maxsize=2)
def _builtin_columns(
    boards: bool,
) -> tuple[
    list[str], list[str], list[str], list[str], list[str], list[str], list[bool], list[bool]
]:
    import json

    rows = builtins(boards=boards)
    return (
        [t.name for t in rows],
        [t.title for t in rows],
        [t.description for t in rows],
        [json.dumps(t.inputSchema) for t in rows],
        [t.definitionHash for t in rows],
        [t.sensitivity.lower() for t in rows],
        # ToolCatalog.IsBackfilledToExistingBots.
        [t.defaultAllow and not t.alwaysAsks and t.sensitivity == "Read" for t in rows],
        [t.name in {"tools.propose_connection", "conversation.request_input"} for t in rows],
    )


async def sync_builtins_if_changed(work: TenantWork, space: UUID, *, boards: bool = False) -> bool:
    """True when the space's built-in rows differed from this server's and were brought up to date.

    A current catalog costs one small read; the definitions themselves are sent only to change it.
    """
    names, titles, descriptions, schemas, hashes, sensitivities, backfill, backfill_ask = (
        _builtin_columns(boards)
    )
    if not await work.connection.fetchval(
        _STALE_BUILTIN, space, names, hashes, titles, sensitivities
    ):
        return False
    await work.connection.fetchval(
        _SYNC_BUILTINS,
        space,
        names,
        titles,
        descriptions,
        schemas,
        hashes,
        sensitivities,
        backfill,
        backfill_ask,
    )
    return True


# The spaces this process found current. Built-ins change only with the server's code, so a space found
# current stays current for the life of the process. Bounded: emptied when full, so a server with very
# many spaces reads each again at most once per fill.
_CURRENT_LIMIT = 10_000
_current: set[UUID] = set()


async def sync_builtins_once(work: TenantWork, space: UUID) -> bool:
    """``sync_builtins_if_changed`` at most once per space per process, for paths that start often.

    Only a read that found the space current is remembered: a sync that wrote may yet be rolled
    back with the caller's transaction, so that space is read again next time. Measured in
    test_catalog_sync_postgres: the remembered check is a set lookup (well under a microsecond)
    where the read costs about 0.35 ms on a realtime call's start.
    """
    if space in _current:
        return False
    if await sync_builtins_if_changed(work, space):
        return True
    if len(_current) >= _CURRENT_LIMIT:
        _current.clear()
    _current.add(space)
    return False
