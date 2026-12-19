"""The space's built-in tool rows kept in step with this server's (ToolCatalog.SyncBuiltinsIfChanged)."""

import time
from statistics import median

import asyncpg
from test_files_postgres import _seed

from drover.catalog import builtins, sync_builtins_if_changed, sync_builtins_once
from drover.data import DatabasePool, TenantContext, TenantScope


async def _sync(app_pool: DatabasePool, space: object, user: object) -> bool:
    async with TenantScope(app_pool.raw_pool, TenantContext(space, user)).begin() as work:  # type: ignore[arg-type]
        changed = await sync_builtins_if_changed(work, space)  # type: ignore[arg-type]
        await work.commit()
    return changed


async def _rows(database: asyncpg.Connection, space: object) -> list[tuple[str, str, str]]:
    rows = await database.fetch(
        """SELECT name,xmin::text,xmax::text FROM tools
            WHERE space_id=$1 AND source_kind='builtin' AND tool_connection_id IS NULL
            ORDER BY name""",
        space,
    )
    return [(row["name"], row["xmin"], row["xmax"]) for row in rows]


async def test_a_current_catalog_is_only_read_and_a_changed_one_is_brought_up_to_date(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    await _sync(app_pool, space, owner.user_id)
    before = await _rows(database, space)

    unchanged = await _sync(app_pool, space, owner.user_id)
    after = await _rows(database, space)

    # Nothing written and nothing locked: every row keeps its version and has no locker.
    assert not unchanged
    assert after == before
    assert {name for name, _, _ in after} >= {tool.name for tool in builtins()}

    shown = next(tool for tool in builtins() if tool.name == "conversation.show")
    await database.execute(
        """UPDATE tools SET description='An older text.',state='missing'
            WHERE space_id=$1 AND name='conversation.show'""",
        space,
    )
    # A built-in that is new to the space: its row and its grants are not there yet.
    await database.execute(
        """DELETE FROM tool_grants WHERE tool_id IN
             (SELECT id FROM tools WHERE space_id=$1 AND name='time.now')""",
        space,
    )
    await database.execute("DELETE FROM tools WHERE space_id=$1 AND name='time.now'", space)

    assert await _sync(app_pool, space, owner.user_id)
    refreshed = await database.fetchrow(
        "SELECT description,state FROM tools WHERE space_id=$1 AND name='conversation.show'", space
    )
    granted = await database.fetchval(
        """SELECT effect FROM tool_grants g JOIN tools t ON t.id=g.tool_id
            WHERE g.bot_id=$1 AND t.name='time.now'""",
        bot,
    )

    assert refreshed is not None
    assert (refreshed["description"], refreshed["state"]) == (shown.description, "available")
    # A read-only built-in granted to new bots is granted to the bots that were already there.
    assert granted == "allow"
    assert not await _sync(app_pool, space, owner.user_id)


async def test_the_check_on_a_current_catalog_is_one_cheap_read(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    owner, _, space, _ = await _seed(database, app_pool)
    await _sync(app_pool, space, owner.user_id)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        took = []
        for _ in range(200):
            started = time.perf_counter()
            assert not await sync_builtins_if_changed(work, space)
            took.append(time.perf_counter() - started)
        await work.commit()
    print(f"\nbuilt-in check when current: median {median(took) * 1000:.3f} ms")
    assert median(took) < 0.05


class _Counting:
    """A tenant transaction's connection that counts the statements sent through it."""

    def __init__(self, work: object) -> None:
        self.work = work
        self.sent = 0

    @property
    def connection(self) -> object:
        self.sent += 1
        return self.work.connection  # type: ignore[attr-defined]


async def test_a_space_found_current_is_not_read_again_in_this_process(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """Built-ins change only with the server's code, so a space found current stays current."""
    owner, _, space, _ = await _seed(database, app_pool)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        counting = _Counting(work)
        assert not await sync_builtins_once(counting, space)  # type: ignore[arg-type]
        first = counting.sent
        assert not await sync_builtins_once(counting, space)  # type: ignore[arg-type]
        await work.commit()
    assert first >= 1
    assert counting.sent == first, "the second call sends no query"
    took = []
    for _ in range(2000):
        started = time.perf_counter()
        await sync_builtins_once(counting, space)  # type: ignore[arg-type]
        took.append(time.perf_counter() - started)
    print(f"\nbuilt-in check once current: median {median(took) * 1_000_000:.2f} us")


async def test_a_space_brought_up_to_date_is_read_again_before_it_is_trusted(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """A sync that wrote may yet roll back, so only a read that found the space current is kept."""
    owner, _, space, _ = await _seed(database, app_pool)
    await database.execute("DELETE FROM tools WHERE space_id=$1 AND name='time.now'", space)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        assert await sync_builtins_once(work, space)
        # Rolled back: the row is missing again.
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        assert await sync_builtins_once(work, space)
        await work.commit()
