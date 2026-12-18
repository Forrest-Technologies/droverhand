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


@lru_cache(maxsize=1)
def builtins() -> tuple[Builtin, ...]:
    payload = Path(__file__).with_name("tools.json").read_bytes()
    return tuple(TypeAdapter(list[Builtin]).validate_json(payload))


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
