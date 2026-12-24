"""Which model a space's index is made with, and how far the index is."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from drover.data import TenantWork
from drover.policy import Policy
from drover.providers.embeddings import EMBEDDERS

type State = Literal["turned_off", "no_extension", "no_model", "filling", "waiting", "up_to_date"]

EXTENSION = "to_regtype('public.vector') IS NOT NULL"
_SENTENCES: dict[State, str] = {
    "turned_off": "Search by meaning is turned off on this server.",
    "no_extension": "Search by meaning is off: this database does not have the vector extension.",
    "no_model": "Search by meaning is off: no model connection offers embeddings.",
    "filling": "Search index: older messages are being added.",
    "up_to_date": "Search index: up to date.",
}
_NOT_ANSWERING = " The model made no embeddings when last asked."


@dataclass(frozen=True, slots=True)
class IndexState:
    state: State
    waiting: int = 0
    failing: bool = False
    connection: UUID | None = None
    model: str | None = None

    @property
    def sentence(self) -> str:
        if self.state == "waiting":
            messages = "message" if self.waiting == 1 else "messages"
            text = f"Search index: {self.waiting} {messages} waiting."
        else:
            text = _SENTENCES[self.state]
        return text + _NOT_ANSWERING if self.failing else text


async def read_state(work: TenantWork, space: UUID, policy: Policy) -> IndexState:
    if not policy.enabled("AllowMemorySearch"):
        return IndexState("turned_off")
    row = await work.connection.fetchrow(
        f"""SELECT {EXTENSION} AS extension,i.model_connection_id,i.model,i.failures,
                   i.filled_at IS NOT NULL AS filled,
                   CASE WHEN i.space_id IS NOT NULL THEN sys.memory_vectors_waiting() END AS waiting
              FROM (SELECT $1::uuid AS space_id) s
              LEFT JOIN memory_indexes i ON i.space_id=s.space_id""",  # noqa: S608 - fixed text.
        space,
    )
    if row is None or not row["extension"]:
        return IndexState("no_extension")
    if row["model"] is None:
        return IndexState("no_model")
    state: State = "filling" if not row["filled"] else "waiting" if row["waiting"] else "up_to_date"
    return IndexState(
        state,
        row["waiting"],
        row["failures"] > 0 and state != "up_to_date",
        row["model_connection_id"],
        row["model"],
    )


async def keep_index(work: TenantWork, space: UUID) -> None:
    """Index with the model in use for as long as it is marked as making embeddings, and with the
    first marked one otherwise. Removing an index removes its vectors, so another model starts
    again from the messages and notes themselves."""
    marked = await work.connection.fetchrow(
        """SELECT c.id,m.model,i.space_id IS NOT NULL AS in_use
             FROM model_catalog m
             JOIN model_connections c ON c.id=m.model_connection_id
             LEFT JOIN memory_indexes i ON i.space_id=c.space_id
               AND i.model_connection_id=c.id AND i.model=m.model
            WHERE c.space_id=$1 AND c.kind=ANY($2::text[]) AND c.status<>'disabled'
              AND m.operator_capabilities->>'embeddings'='true'
            ORDER BY in_use DESC,c.id,m.model LIMIT 1""",
        space,
        list(EMBEDDERS),
    )
    if marked and marked["in_use"]:
        return
    await work.connection.execute("DELETE FROM memory_indexes WHERE space_id=$1", space)
    if marked:
        await work.connection.execute(
            """INSERT INTO memory_indexes(space_id,model_connection_id,model) VALUES($1,$2,$3)
               ON CONFLICT DO NOTHING""",
            space,
            marked["id"],
            marked["model"],
        )
