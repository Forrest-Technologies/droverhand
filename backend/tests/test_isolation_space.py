"""One case per table that carries space_id: space A must never read, change, delete, insert
into, move rows into, or point at the rows of space B. Ported from SpaceIsolationTests.cs."""

from __future__ import annotations

from collections.abc import AsyncIterator

import isolation_checks as checks
import pytest
import pytest_asyncio
from isolation_harness import (
    SPACE_TABLES,
    SPACE_TABLES_WITH_SPACE_PARENT,
    Harness,
    module_harness,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def harness() -> AsyncIterator[Harness]:
    async with module_harness() as found:
        yield found


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_space_a_cannot_select_space_bs_rows(harness: Harness, table: str) -> None:
    await checks.space_cannot_select_other_space(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_space_a_cannot_update_space_bs_rows(harness: Harness, table: str) -> None:
    await checks.space_cannot_update_other_space(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_space_a_cannot_delete_space_bs_rows(harness: Harness, table: str) -> None:
    await checks.space_cannot_delete_other_space(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_space_a_cannot_insert_a_row_with_space_bs_id(harness: Harness, table: str) -> None:
    await checks.space_cannot_insert_with_other_space_id(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_space_a_cannot_move_a_row_into_space_b(harness: Harness, table: str) -> None:
    await checks.space_cannot_move_row_into_other_space(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES_WITH_SPACE_PARENT)
async def test_space_a_cannot_reference_a_parent_row_of_space_b(
    harness: Harness, table: str
) -> None:
    await checks.space_cannot_reference_other_space_parent(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_with_no_tenant_set_nothing_is_visible_and_inserts_fail(
    harness: Harness, table: str
) -> None:
    await checks.space_sees_nothing_with_no_tenant(harness, table)


@pytest.mark.parametrize("table", SPACE_TABLES)
async def test_the_app_cannot_truncate_a_tenant_table(harness: Harness, table: str) -> None:
    await checks.space_cannot_truncate(harness, table)
