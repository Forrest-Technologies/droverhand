"""One case per table that carries user_id: user A1 must never read, change, delete, insert, or
take over the rows of user B1, and a user's rows follow them into every space.
Ported from UserIsolationTests.cs."""

from __future__ import annotations

from collections.abc import AsyncIterator

import isolation_checks as checks
import pytest
import pytest_asyncio
from isolation_harness import USER_TABLES, Harness, module_harness

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def harness() -> AsyncIterator[Harness]:
    async with module_harness() as found:
        yield found


@pytest.mark.parametrize("table", USER_TABLES)
async def test_user_a1_cannot_select_user_b1s_rows(harness: Harness, table: str) -> None:
    await checks.user_cannot_select_other_user(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_user_a1_cannot_update_user_b1s_rows(harness: Harness, table: str) -> None:
    await checks.user_cannot_update_other_user(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_user_a1_cannot_delete_user_b1s_rows(harness: Harness, table: str) -> None:
    await checks.user_cannot_delete_other_user(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_user_a1_cannot_insert_a_row_for_user_b1(harness: Harness, table: str) -> None:
    await checks.user_cannot_insert_for_other_user(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_user_a1_cannot_give_a_row_to_user_b1(harness: Harness, table: str) -> None:
    await checks.user_cannot_give_row_to_other_user(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_a_users_rows_are_theirs_in_every_space(harness: Harness, table: str) -> None:
    await checks.user_rows_follow_user_into_every_space(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_with_no_tenant_set_nothing_is_visible_and_inserts_fail(
    harness: Harness, table: str
) -> None:
    await checks.user_sees_nothing_with_no_tenant(harness, table)


@pytest.mark.parametrize("table", USER_TABLES)
async def test_the_app_cannot_truncate_a_user_table(harness: Harness, table: str) -> None:
    await checks.user_cannot_truncate(harness, table)
