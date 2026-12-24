"""What only the vector extension itself can show. The database image that compose.yaml pins and CI
runs has it. On a server without it these fail and say so: they are never skipped."""

import asyncpg
import pytest
from embedding_space import (
    add_message,
    add_note,
    add_run,
    add_thread,
)
from test_memory_search_postgres import _space

from drover.data import DatabasePool


async def _need_the_extension(database: asyncpg.Connection) -> None:
    version = await database.fetchval("SELECT extversion FROM pg_extension WHERE extname='vector'")
    if version is None:
        pytest.fail(
            "This PostgreSQL has no vector extension, so search by meaning cannot be tested "
            "whole. Run this file on the database image that compose.yaml pins."
        )


async def test_database_setup_creates_the_extension_in_the_public_schema(
    database: asyncpg.Connection,
) -> None:
    await _need_the_extension(database)
    assert await database.fetchval("SELECT to_regtype('public.vector') IS NOT NULL")


async def test_the_stored_vector_round_trips_and_the_nearest_is_found_through_raw_sql(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await _need_the_extension(database)
    async with _space(database, app_pool) as space:
        thread = await add_thread(database, space.id, space.bot, space.owner)
        layout = await add_message(database, thread, "We put the logo at the top, in green.")
        await add_message(database, thread, "Book the beach house for June.")
        await add_note(database, space.id, space.owner, space.bot, "Wants every bill as a PDF.")
        await space.index()

        async with space.scope().begin() as work:
            stored = await work.connection.fetchval(
                "SELECT embedding FROM memory_vectors WHERE message_id=$1", layout
            )
            assert stored == pytest.approx([1.0, 0.0, 0.1])
            distance = await work.connection.fetchval(
                """SELECT embedding::vector <=> $2::real[]::vector FROM memory_vectors
                    WHERE message_id=$1""",
                layout,
                [0.0, 1.0, 0.1],
            )
        assert distance == pytest.approx(1 - 0.01 / 1.01)

        claim = await add_run(database, thread, space.owner)
        found = await space.found(claim, "What did we decide about the invoice?")
        assert set(found[:2]) == {
            "We put the logo at the top, in green.",
            "Wants every bill as a PDF.",
        }
        assert found[2:] == ["Book the beach house for June."]

        # Vectors of another length in the same table are left alone, not compared.
        await space.choose("second")
        await space.index()
        await database.execute(
            """UPDATE memory_vectors SET embedding=array[1,2]::real[],dimensions=2
                WHERE message_id=$1""",
            layout,
        )
        assert "We put the logo at the top, in green." not in await space.found(claim, "invoice")
