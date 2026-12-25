"""What one space, one member, and one user must never do to another's rows.

Ported from SpaceChecks.cs, AudienceChecks.cs and UserChecks.cs. Each check makes its rows,
acts through TenantScope as drover_app, and raises IsolationViolation when the database allows
what it must refuse. Every check also proves the row it cannot reach does exist.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial
from uuid import UUID

from isolation_catalog import AUDIENCE_USER_ID, SPACE_ID, USER_ID, Ownership
from isolation_harness import (
    FOREIGN_KEY_REFUSED,
    POLICY_REFUSED,
    Harness,
    Session,
    Table,
    World,
    expect,
    expect_refused,
)
from isolation_seeders import EVERYONE_ID, Placement, SeededRow

# ---------------------------------------------------------------- space


def _in_a(table: Table, world: World) -> UUID:
    # A table whose rows act for one person acts as the traveler, who belongs to both spaces:
    # only the space can then be what stops them.
    return world.traveler if table.seeder.one_person else world.user_a1


def _in_b(table: Table, world: World) -> UUID:
    return world.traveler if table.seeder.one_person else world.user_b1


async def _arrange_space(harness: Harness, name: str) -> tuple[Table, World, SeededRow, SeededRow]:
    table = harness.table(name)
    world = await harness.new_world()
    own = await harness.seed(table, Placement.shared(world.space_a, _in_a(table, world)))
    other = await harness.seed(table, Placement.shared(world.space_b, _in_b(table, world)))
    return table, world, own, other


async def space_cannot_select_other_space(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_space(harness, name)
    async with harness.session(world.space_b, _in_b(table, world)) as as_b:
        expect(
            await harness.count_row(as_b, table, other) == 1,
            f"Control: space B cannot see its own row in '{name}'.",
        )
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        expect(
            await harness.count_row(as_a, table, own) == 1,
            f"Control: space A cannot see its own row in '{name}'.",
        )
        expect(
            await harness.count_row(as_a, table, other) == 0,
            f"Space A selected space B's row in '{name}' by key.",
        )
        leaked = await as_a.count(
            f"SELECT count(*) FROM {table.quoted} WHERE space_id = $1",  # noqa: S608 - names from pg_catalog, values bound
            world.space_b,
        )
        expect(leaked == 0, f"Space A selected {leaked} row(s) of space B in '{name}'.")


async def space_sees_nothing_with_no_tenant(harness: Harness, name: str) -> None:
    table, world, own, _ = await _arrange_space(harness, name)
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        expect(
            await harness.count_row(as_a, table, own) == 1,
            f"Control: space A cannot see its own row in '{name}'.",
        )
    async with harness.session(None, None) as nobody:
        visible = await nobody.count(f"SELECT count(*) FROM {table.quoted}")  # noqa: S608 - names from pg_catalog, values bound
        expect(visible == 0, f"With no tenant set, {visible} row(s) of '{name}' were visible.")
    values = await harness.compose(
        table, Placement.shared(world.space_a, _in_a(table, world)), own.parents
    )
    async with harness.session(None, None) as nobody:
        await expect_refused(
            f"Insert into '{name}' with no tenant set",
            POLICY_REFUSED,
            lambda: harness.insert(nobody, table, values),
        )


async def space_cannot_update_other_space(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_space(harness, name)
    if table.grants.cannot_update:
        # The app role cannot update the table at all, which refuses even its own space's row.
        async with harness.session(world.space_a, _in_a(table, world)) as refused:
            await expect_refused(
                f"Space A updating a row of space B in '{name}'",
                POLICY_REFUSED,
                lambda: harness.touch_row(refused, table, other),
            )
        return
    if table.grants.append_only:
        await _refuse_mutation(harness, table, world, own, other, harness.touch_row)
        return
    async with harness.session(world.space_b, _in_b(table, world)) as as_b:
        expect(
            await harness.touch_row(as_b, table, other) == 1,
            f"Control: space B cannot update its own row in '{name}'.",
        )
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        expect(
            await harness.touch_row(as_a, table, own) == 1,
            f"Control: space A cannot update its own row in '{name}'.",
        )
        changed = await harness.touch_row(as_a, table, other)
        expect(changed == 0, f"Space A updated {changed} row(s) of space B in '{name}'.")


async def space_cannot_delete_other_space(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_space(harness, name)
    if table.grants.append_only:
        await _refuse_mutation(harness, table, world, own, other, harness.delete_row)
        return
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        expect(
            await harness.delete_row(as_a, table, own) == 1,
            f"Control: space A cannot delete its own row in '{name}'.",
        )
        deleted = await harness.delete_row(as_a, table, other)
        expect(deleted == 0, f"Space A deleted {deleted} row(s) of space B in '{name}'.")
        await as_a.commit()
    async with harness.session(world.space_b, _in_b(table, world)) as as_b:
        expect(
            await harness.count_row(as_b, table, other) == 1,
            f"Space B's row in '{name}' is gone after space A's delete.",
        )


async def space_cannot_insert_with_other_space_id(harness: Harness, name: str) -> None:
    table, world, _, other = await _arrange_space(harness, name)
    values = await harness.compose(
        table, Placement.shared(world.space_b, _in_b(table, world)), other.parents
    )
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        await expect_refused(
            f"Space A inserting a row of space B into '{name}'",
            POLICY_REFUSED,
            lambda: harness.insert(as_a, table, values),
        )


async def space_cannot_move_row_into_other_space(harness: Harness, name: str) -> None:
    table, world, own, _ = await _arrange_space(harness, name)
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        await expect_refused(
            f"Space A moving its row in '{name}' into space B",
            POLICY_REFUSED,
            lambda: harness.set_column(as_a, table, own, SPACE_ID, world.space_b),
        )


async def space_cannot_truncate(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_space(harness, name)

    async def truncate(session: Session, target: Table, row: SeededRow) -> int:
        del row
        return await session.execute(f"TRUNCATE {target.quoted}")

    await _refuse_mutation(harness, table, world, own, other, truncate)


async def space_cannot_reference_other_space_parent(harness: Harness, name: str) -> None:
    """A row in space A may not point at space B's parent row."""
    table, world, own, other = await _arrange_space(harness, name)
    parents = harness.tenant_parents(table, Ownership.SPACE, Ownership.AUDIENCE)
    expect(len(parents) > 0, f"'{name}' has no space-owned parent, so this check does not apply.")
    for parent in parents:
        keys = [key for key in table.shape.foreign_keys if key.parent == parent.name]
        only_discriminators = all(
            column in (SPACE_ID, AUDIENCE_USER_ID) for key in keys for column in key.columns
        )
        if only_discriminators:
            # The key pairs (space_id, audience_user_id) with another space's member.
            cross = Placement.private(world.space_a, world.user_b1)
            cross_values = await harness.compose(table, cross, own.parents)
            async with harness.session(world.space_a, world.user_b1) as as_a_with_b_user:
                await expect_refused(
                    f"Space A inserting a row into '{name}' that points at space B's row in "
                    f"'{parent.name}'",
                    FOREIGN_KEY_REFUSED,
                    partial(harness.insert, as_a_with_b_user, table, cross_values),
                )
            continue
        pointing = dict(own.parents)
        pointing[parent.name] = other.parents[parent.name]
        values = await harness.compose(
            table, Placement.shared(world.space_a, _in_a(table, world)), pointing
        )
        async with harness.session(world.space_a, _in_a(table, world)) as as_a:
            if table.shape.primary_key == (SPACE_ID,) or _one_row_per_person(table):
                # A space or a person has one such row. The seeded one would be refused as a second
                # first.
                await as_a.execute(f"DELETE FROM {table.quoted}")  # noqa: S608 - names from pg_catalog
            await expect_refused(
                f"Space A inserting a row into '{name}' that points at space B's row in "
                f"'{parent.name}'",
                FOREIGN_KEY_REFUSED,
                partial(harness.insert, as_a, table, values),
            )


Mutation = Callable[[Session, Table, SeededRow], Awaitable[int]]


async def _refuse_mutation(
    harness: Harness, table: Table, world: World, own: SeededRow, other: SeededRow, mutate: Mutation
) -> None:
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        own_before = await harness.snapshot(as_a, table, own)
    async with harness.session(world.space_b, _in_b(table, world)) as as_b:
        other_before = await harness.snapshot(as_b, table, other)
    expect(
        own_before is not None and other_before is not None,
        f"Control: missing rows in '{table.name}'.",
    )
    for row in (own, other):
        async with harness.session(world.space_a, _in_a(table, world)) as attempt:
            await expect_refused(
                f"Mutating append-only or truncating table '{table.name}'",
                POLICY_REFUSED,
                partial(mutate, attempt, table, row),
            )
    async with harness.session(world.space_a, _in_a(table, world)) as as_a:
        expect(
            await harness.snapshot(as_a, table, own) == own_before,
            f"Space A's row in '{table.name}' changed after a refused mutation.",
        )
    async with harness.session(world.space_b, _in_b(table, world)) as as_b:
        expect(
            await harness.snapshot(as_b, table, other) == other_before,
            f"Space B's row in '{table.name}' changed after a refused mutation.",
        )


# ---------------------------------------------------------------- audience (members of one space)


def _one_row_per_person(table: Table) -> bool:
    return table.seeder.one_person and table.shape.primary_key == (SPACE_ID, AUDIENCE_USER_ID)


async def _arrange_audience(
    harness: Harness, name: str
) -> tuple[Table, World, SeededRow, SeededRow]:
    table = harness.table(name)
    world = await harness.new_world()
    mine = await harness.seed(table, Placement.private(world.space_a, world.user_a1))
    if _one_row_per_person(table):
        # Such a table is never shared, and a person's second row is refused by its key.
        return table, world, mine, mine
    shared = await harness.seed(table, Placement.shared(world.space_a, world.user_a1))
    return table, world, mine, shared


async def audience_cannot_select_private_rows(harness: Harness, name: str) -> None:
    table, world, mine, shared = await _arrange_audience(harness, name)
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        expect(
            await harness.count_row(as_a1, table, mine) == 1,
            f"Control: A1 cannot see their private row in '{name}'.",
        )
    if table.seeder.one_person:
        theirs = await harness.seed(table, Placement.private(world.space_a, world.user_a2))
        async with harness.session(world.space_a, world.user_a2) as as_a2:
            expect(
                await harness.count_row(as_a2, table, theirs) == 1,
                f"Control: A2 cannot see their own row in '{name}'.",
            )
    else:
        async with harness.session(world.space_a, world.user_a2) as as_a2:
            expect(
                await harness.count_row(as_a2, table, shared) == 1,
                f"Control: A2 cannot see a shared row in '{name}'.",
            )
    async with harness.session(world.space_a, world.user_a2) as as_a2:
        expect(
            await harness.count_row(as_a2, table, mine) == 0,
            f"A2 selected A1's private row in '{name}' by key.",
        )
        leaked = await as_a2.count(
            f"SELECT count(*) FROM {table.quoted} WHERE audience_user_id = $1",  # noqa: S608 - names from pg_catalog, values bound
            world.user_a1,
        )
        expect(leaked == 0, f"A2 selected {leaked} private row(s) of A1 in '{name}'.")


async def audience_cannot_update_private_rows(harness: Harness, name: str) -> None:
    table, world, mine, _ = await _arrange_audience(harness, name)
    if table.grants.cannot_update:
        async with harness.session(world.space_a, world.user_a2) as refused:
            await expect_refused(
                f"A2 updating a row of '{name}'",
                POLICY_REFUSED,
                lambda: harness.touch_row(refused, table, mine),
            )
        return
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        expect(
            await harness.touch_row(as_a1, table, mine) == 1,
            f"Control: A1 cannot update their private row in '{name}'.",
        )
    async with harness.session(world.space_a, world.user_a2) as as_a2:
        changed = await harness.touch_row(as_a2, table, mine)
        expect(changed == 0, f"A2 updated {changed} private row(s) of A1 in '{name}'.")


async def audience_cannot_delete_private_rows(harness: Harness, name: str) -> None:
    table, world, mine, _ = await _arrange_audience(harness, name)
    own = await harness.seed(table, Placement.private(world.space_a, world.user_a2))
    async with harness.session(world.space_a, world.user_a2) as as_a2:
        expect(
            await harness.delete_row(as_a2, table, own) == 1,
            f"Control: A2 cannot delete their private row in '{name}'.",
        )
        deleted = await harness.delete_row(as_a2, table, mine)
        expect(deleted == 0, f"A2 deleted {deleted} private row(s) of A1 in '{name}'.")
        await as_a2.commit()
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        expect(
            await harness.count_row(as_a1, table, mine) == 1,
            f"A1's private row in '{name}' is gone after A2's delete.",
        )


async def audience_cannot_insert_addressed_to_other(harness: Harness, name: str) -> None:
    table, world, mine, _ = await _arrange_audience(harness, name)
    addressed_to_a1 = Placement(world.space_a, world.user_a1, world.user_a2)
    values = await harness.compose(table, addressed_to_a1, mine.parents)
    async with harness.session(world.space_a, world.user_a2) as as_a2:
        await expect_refused(
            f"A2 inserting a row addressed to A1 into '{name}'",
            POLICY_REFUSED,
            lambda: harness.insert(as_a2, table, values),
        )


async def audience_cannot_hand_row_to_other(harness: Harness, name: str) -> None:
    table, world, mine, _ = await _arrange_audience(harness, name)
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        await expect_refused(
            f"A1 addressing their private row in '{name}' to A2",
            POLICY_REFUSED,
            lambda: harness.set_column(as_a1, table, mine, AUDIENCE_USER_ID, world.user_a2),
        )


async def audience_cannot_share_one_person_row(harness: Harness, name: str) -> None:
    """A table that acts for one person refuses the shared audience, on insert and on update."""
    table, world, mine, _ = await _arrange_audience(harness, name)
    expect(table.seeder.one_person, f"'{name}' can be shared, so this check does not apply.")
    values = await harness.compose(
        table, Placement.private(world.space_a, world.user_a1), mine.parents
    )
    values[AUDIENCE_USER_ID] = EVERYONE_ID
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        await expect_refused(
            f"A1 inserting a row addressed to everyone into '{name}'",
            POLICY_REFUSED,
            lambda: harness.insert(as_a1, table, values),
        )
    async with harness.session(world.space_a, world.user_a1) as again:
        await expect_refused(
            f"A1 sharing their row in '{name}' with everyone",
            POLICY_REFUSED,
            lambda: harness.set_column(again, table, mine, AUDIENCE_USER_ID, EVERYONE_ID),
        )


def _require_audience_parent(harness: Harness, table: Table) -> None:
    expect(
        len(harness.tenant_parents(table, Ownership.AUDIENCE)) > 0,
        f"'{table.name}' has no parent with an audience, so this check does not apply.",
    )


async def audience_child_cannot_be_wider_than_parent(harness: Harness, name: str) -> None:
    table, world, mine, _ = await _arrange_audience(harness, name)
    _require_audience_parent(harness, table)
    if table.seeder.one_person:
        # A one-person child cannot point at another member's private parent row.
        child = await harness.compose(
            table, Placement.private(world.space_a, world.user_a2), mine.parents
        )
        async with harness.session(world.space_a, world.user_a2) as as_a2:
            await expect_refused(
                f"A2 inserting a row into '{name}' under A1's private parent",
                FOREIGN_KEY_REFUSED,
                lambda: harness.insert(as_a2, table, child),
            )
        return
    wider = await harness.compose(
        table, Placement.shared(world.space_a, world.user_a1), mine.parents
    )
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        await expect_refused(
            f"Inserting a shared row into '{name}' under a private parent",
            FOREIGN_KEY_REFUSED,
            lambda: harness.insert(as_a1, table, wider),
        )


async def audience_child_cannot_be_widened_beyond_parent(harness: Harness, name: str) -> None:
    table, world, mine, _ = await _arrange_audience(harness, name)
    _require_audience_parent(harness, table)
    refused_by = (
        POLICY_REFUSED
        if table.grants.cannot_update or table.seeder.one_person
        else FOREIGN_KEY_REFUSED
    )
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        await expect_refused(
            f"Sharing a row of '{name}' while its parent stays private",
            refused_by,
            lambda: harness.set_column(as_a1, table, mine, AUDIENCE_USER_ID, EVERYONE_ID),
        )


async def audience_sharing_parent_shares_child(harness: Harness, name: str) -> None:
    """Sharing the topmost parent shares every row beneath it, in one statement."""
    table, world, mine, _ = await _arrange_audience(harness, name)
    _require_audience_parent(harness, table)
    root = mine
    while parents := harness.tenant_parents(harness.table(root.table), Ownership.AUDIENCE):
        root = root.parents[parents[0].name]
    root_table = harness.table(root.table)
    async with harness.session(world.space_a, world.user_a2) as before:
        expect(
            await harness.count_row(before, table, mine) == 0,
            f"Control: A2 can see A1's private row in '{name}'.",
        )
    if root_table.seeder.one_person:
        # A one-person parent can never be shared, so the child stays private to A1.
        async with harness.session(world.space_a, world.user_a1) as refused:
            await expect_refused(
                f"A1 sharing a one-person parent '{root.table}'",
                POLICY_REFUSED,
                lambda: harness.set_column(
                    refused, root_table, root, AUDIENCE_USER_ID, EVERYONE_ID
                ),
            )
        async with harness.session(world.space_a, world.user_a2) as hidden:
            expect(
                await harness.count_row(hidden, table, mine) == 0,
                f"A2 can see A1's row in '{name}' after a refused share of '{root.table}'.",
            )
        return
    async with harness.session(world.space_a, world.user_a1) as as_a1:
        shared = await harness.set_column(as_a1, root_table, root, AUDIENCE_USER_ID, EVERYONE_ID)
        expect(shared == 1, f"A1 could not share their row in '{root.table}'.")
        await as_a1.commit()
    async with harness.session(world.space_a, world.user_a2) as as_a2:
        expect(
            await harness.count_row(as_a2, table, mine) == 1,
            f"Sharing '{root.table}' did not share the row in '{name}' beneath it.",
        )


# ---------------------------------------------------------------- user-owned


async def _arrange_user(harness: Harness, name: str) -> tuple[Table, World, SeededRow, SeededRow]:
    table = harness.table(name)
    world = await harness.new_world()
    own = await harness.seed(table, Placement.owned_by(world.user_a1))
    other = await harness.seed(table, Placement.owned_by(world.user_b1))
    return table, world, own, other


async def user_cannot_select_other_user(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_user(harness, name)
    async with harness.session(None, world.user_b1) as as_b:
        expect(
            await harness.count_row(as_b, table, other) == 1,
            f"Control: user B1 cannot see their own row in '{name}'.",
        )
    async with harness.session(None, world.user_a1) as as_a:
        expect(
            await harness.count_row(as_a, table, own) == 1,
            f"Control: user A1 cannot see their own row in '{name}'.",
        )
        expect(
            await harness.count_row(as_a, table, other) == 0,
            f"User A1 selected user B1's row in '{name}' by key.",
        )
        leaked = await as_a.count(
            f"SELECT count(*) FROM {table.quoted} WHERE user_id = $1",  # noqa: S608 - names from pg_catalog, values bound
            world.user_b1,
        )
        expect(leaked == 0, f"User A1 selected {leaked} row(s) of user B1 in '{name}'.")
    # Also from inside a space both are near: A1 working in space A still cannot see B1's row.
    async with harness.session(world.space_a, world.user_a1) as in_space:
        expect(
            await harness.count_row(in_space, table, other) == 0,
            f"User A1 working in space A selected user B1's row in '{name}'.",
        )


async def user_sees_nothing_with_no_tenant(harness: Harness, name: str) -> None:
    table, world, own, _ = await _arrange_user(harness, name)
    async with harness.session(None, world.user_a1) as as_a:
        expect(
            await harness.count_row(as_a, table, own) == 1,
            f"Control: user A1 cannot see their own row in '{name}'.",
        )
    async with harness.session(None, None) as nobody:
        visible = await nobody.count(f"SELECT count(*) FROM {table.quoted}")  # noqa: S608 - names from pg_catalog, values bound
        expect(visible == 0, f"With no tenant set, {visible} row(s) of '{name}' were visible.")
    values = await harness.compose(table, Placement.owned_by(world.user_a1), own.parents)
    async with harness.session(None, None) as nobody:
        await expect_refused(
            f"Insert into '{name}' with no tenant set",
            POLICY_REFUSED,
            lambda: harness.insert(nobody, table, values),
        )


async def user_rows_follow_user_into_every_space(harness: Harness, name: str) -> None:
    table = harness.table(name)
    world = await harness.new_world()
    row = await harness.seed(table, Placement.owned_by(world.traveler))
    for space in (world.space_a, world.space_b, None):
        async with harness.session(space, world.traveler) as session:
            expect(
                await harness.count_row(session, table, row) == 1,
                f"The traveler cannot see their own row in '{name}' while working in space "
                f"{space or '(none)'}.",
            )


async def user_cannot_update_other_user(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_user(harness, name)
    async with harness.session(None, world.user_b1) as as_b:
        expect(
            await harness.touch_row(as_b, table, other) == 1,
            f"Control: user B1 cannot update their own row in '{name}'.",
        )
    async with harness.session(None, world.user_a1) as as_a:
        expect(
            await harness.touch_row(as_a, table, own) == 1,
            f"Control: user A1 cannot update their own row in '{name}'.",
        )
        changed = await harness.touch_row(as_a, table, other)
        expect(changed == 0, f"User A1 updated {changed} row(s) of user B1 in '{name}'.")


async def user_cannot_delete_other_user(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_user(harness, name)
    async with harness.session(None, world.user_a1) as as_a:
        expect(
            await harness.delete_row(as_a, table, own) == 1,
            f"Control: user A1 cannot delete their own row in '{name}'.",
        )
        deleted = await harness.delete_row(as_a, table, other)
        expect(deleted == 0, f"User A1 deleted {deleted} row(s) of user B1 in '{name}'.")
        await as_a.commit()
    async with harness.session(None, world.user_b1) as as_b:
        expect(
            await harness.count_row(as_b, table, other) == 1,
            f"User B1's row in '{name}' is gone after A1's delete.",
        )


async def user_cannot_insert_for_other_user(harness: Harness, name: str) -> None:
    table, world, _, other = await _arrange_user(harness, name)
    values = await harness.compose(table, Placement.owned_by(world.user_b1), other.parents)
    async with harness.session(None, world.user_a1) as as_a:
        await expect_refused(
            f"User A1 inserting a row of user B1 into '{name}'",
            POLICY_REFUSED,
            lambda: harness.insert(as_a, table, values),
        )


async def user_cannot_give_row_to_other_user(harness: Harness, name: str) -> None:
    table, world, own, _ = await _arrange_user(harness, name)
    async with harness.session(None, world.user_a1) as as_a:
        await expect_refused(
            f"User A1 giving their row in '{name}' to user B1",
            POLICY_REFUSED,
            lambda: harness.set_column(as_a, table, own, USER_ID, world.user_b1),
        )


async def user_cannot_truncate(harness: Harness, name: str) -> None:
    table, world, own, other = await _arrange_user(harness, name)
    for row, owner in ((own, world.user_a1), (other, world.user_b1)):
        async with harness.session(None, owner) as session:
            before = await harness.snapshot(session, table, row)
        expect(before is not None, f"Control: missing row in '{name}'.")
        async with harness.session(None, world.user_a1) as attempt:
            await expect_refused(
                f"User A1 truncating '{name}'",
                POLICY_REFUSED,
                lambda: attempt.execute(f"TRUNCATE {table.quoted}"),
            )
        async with harness.session(None, owner) as session:
            expect(
                await harness.snapshot(session, table, row) == before,
                f"A row of '{name}' changed after a refused truncate.",
            )
