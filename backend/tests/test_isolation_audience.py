"""One case per table that carries audience_user_id: inside one space, user 2 must never read,
change, delete, or address a row to user 1, and a child must never reach more people than its
parent. Ported from AudienceIsolationTests.cs."""

from __future__ import annotations

from collections.abc import AsyncIterator

import isolation_checks as checks
import pytest
import pytest_asyncio
from isolation_harness import (
    AUDIENCE_TABLES,
    AUDIENCE_TABLES_WITH_AUDIENCE_PARENT,
    ONE_PERSON_TABLES,
    Harness,
    module_harness,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def harness() -> AsyncIterator[Harness]:
    async with module_harness() as found:
        yield found


@pytest.mark.parametrize("table", AUDIENCE_TABLES)
async def test_user_2_cannot_select_user_1s_private_rows(harness: Harness, table: str) -> None:
    await checks.audience_cannot_select_private_rows(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES)
async def test_user_2_cannot_update_user_1s_private_rows(harness: Harness, table: str) -> None:
    await checks.audience_cannot_update_private_rows(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES)
async def test_user_2_cannot_delete_user_1s_private_rows(harness: Harness, table: str) -> None:
    await checks.audience_cannot_delete_private_rows(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES)
async def test_user_2_cannot_insert_a_row_addressed_to_user_1(harness: Harness, table: str) -> None:
    await checks.audience_cannot_insert_addressed_to_other(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES)
async def test_user_1_cannot_hand_a_private_row_to_user_2(harness: Harness, table: str) -> None:
    await checks.audience_cannot_hand_row_to_other(harness, table)


@pytest.mark.parametrize("table", ONE_PERSON_TABLES)
async def test_a_row_meant_for_one_person_cannot_be_shared(harness: Harness, table: str) -> None:
    await checks.audience_cannot_share_one_person_row(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES_WITH_AUDIENCE_PARENT)
async def test_a_child_cannot_be_inserted_with_a_wider_audience_than_its_parent(
    harness: Harness, table: str
) -> None:
    await checks.audience_child_cannot_be_wider_than_parent(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES_WITH_AUDIENCE_PARENT)
async def test_a_child_cannot_be_shared_while_its_parent_is_private(
    harness: Harness, table: str
) -> None:
    await checks.audience_child_cannot_be_widened_beyond_parent(harness, table)


@pytest.mark.parametrize("table", AUDIENCE_TABLES_WITH_AUDIENCE_PARENT)
async def test_sharing_the_parent_shares_the_child(harness: Harness, table: str) -> None:
    await checks.audience_sharing_parent_shares_child(harness, table)
