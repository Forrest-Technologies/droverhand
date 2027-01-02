"""One seeder per table that belongs to a space or a user: the columns of one valid row.

Ported from tests/Drover.Data.Tests/Seeders. A seeder leaves out what the database fills in and
the discriminators (space_id, audience_user_id, user_id) the suite sets itself from the row's
placement, so it cannot get them wrong. A column that points at a parent row uses ``seed.parent``,
so the suite can aim it at another space's row and see the database refuse.

Adding a table means adding one entry to SEEDERS; the coverage gate fails until it is there.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from isolation_catalog import EVERYONE, Ownership

from drover.ids import uuid7

if TYPE_CHECKING:
    from isolation_harness import Harness, Session, Table

Row = dict[str, Any]
Key = dict[str, Any]
EVERYONE_ID = UUID(EVERYONE)


async def seed_public_prices(session: Session) -> str:
    """The global price table already has its one row from the migration."""
    rates = json.dumps({"google": {"gemini-pro-latest": {"base": ["2", "12", "0.2"], "tiers": []}}})
    assert (
        await session.execute(
            "UPDATE model_price_cache SET prices=$1::jsonb,changed_at=now()", rates
        )
        == 1
    )
    return rates


@dataclass(frozen=True, slots=True)
class Placement:
    """Whose space a row is in, which audience may read it, and which user acts for or owns it."""

    space_id: UUID | None
    audience: UUID
    user: UUID

    @staticmethod
    def shared(space_id: UUID, user: UUID) -> Placement:
        return Placement(space_id, EVERYONE_ID, user)

    @staticmethod
    def private(space_id: UUID, user: UUID) -> Placement:
        return Placement(space_id, user, user)

    @staticmethod
    def owned_by(user: UUID) -> Placement:
        return Placement(None, EVERYONE_ID, user)


@dataclass(frozen=True, slots=True)
class SeededRow:
    table: str
    key: Key
    placement: Placement
    parents: Mapping[str, SeededRow]
    more: tuple[SeededRow, ...] = ()


@dataclass(frozen=True, slots=True)
class SeedRow:
    """What a seeder is given: the row's placement, its parent rows, and a fresh user if asked."""

    table: str
    placement: Placement
    parents: Mapping[str, SeededRow]
    fresh_user: UUID | None = None

    def parent(self, parent_table: str, column: str = "id") -> Any:
        if parent_table not in self.parents:
            raise LookupError(f"'{self.table}' has no parent row in '{parent_table}'.")
        return self.parents[parent_table].key[column]

    def parent_of(self, parent_table: str, ancestor_table: str, column: str = "id") -> Any:
        """A key column of the row ``parent_table`` itself points at in ``ancestor_table``.

        The suite seeds each parent on its own, so two parents that have to name the same row do not.
        """
        parent = self.parents.get(parent_table)
        if parent is None or ancestor_table not in parent.parents:
            raise LookupError(
                f"'{self.table}' has no '{ancestor_table}' row above '{parent_table}'."
            )
        return parent.parents[ancestor_table].key[column]

    def parent_space_id(self, parent_table: str) -> UUID | None:
        parent = self.parents.get(parent_table)
        return parent.placement.space_id if parent is not None else None

    @property
    def user(self) -> UUID:
        return self.placement.user


_card_numbers = itertools.count(3)


def board_card(seed: SeedRow) -> Row:
    # A card has one assignee. Exercise each foreign key with its own assignment.
    bot = seed.parent("bots")
    member = seed.parent("memberships")
    return {
        "project_id": seed.parent("projects"),
        "number": next(_card_numbers),
        "request_id": uuid7(),
        "creator": seed.user,
        "title": unique("card"),
        **(
            {"bot_id": bot}
            if seed.parent_space_id("bots") != seed.placement.space_id
            else {"member_id": member}
        ),
    }


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def now() -> datetime:
    return datetime.now(UTC)


InsertHook = Callable[["Harness", "Session", "Table", Placement, Row], Awaitable[Key]]


@dataclass(frozen=True, slots=True)
class Seeder:
    """How to make one valid row of a table, and the class the table is declared to belong to.

    ``one_person``: rows always act for one person and are never shared; the suite then addresses
    every row it would have shared to the acting user, and proves the shared audience is refused.
    ``extra_rows``: other row shapes seeded beside the main one, so every shape meets row-level
    security on insert. ``insert``: a table whose rows only another table's trigger produces.
    ``key_parents``: parent tables reached only through a foreign key made of discriminator
    columns (space_id, audience_user_id), which no column of the row names.
    """

    ownership: Ownership
    row: Callable[[SeedRow], Row]
    one_person: bool = False
    needs_user: bool = False
    extra_rows: Callable[[SeedRow], list[Row]] = field(default=lambda _seed: [])
    insert: InsertHook | None = None
    key_parents: tuple[str, ...] = ()


# --- Rows that need more than columns ---

_positions = itertools.count(1)


def _memory_model(seed: SeedRow) -> Row:
    """A space holds one choice for each use, so a row aimed at another space's connection is the
    other use: the foreign key is then what refuses it, not the primary key."""
    own = seed.parent_space_id("model_connections") == seed.placement.space_id
    return {
        "use": "embedding" if own else "chat",
        "model_connection_id": seed.parent("model_connections"),
        "model": "test-model",
        "dimensions": 3 if own else None,
        "chosen_by_user_id": seed.user,
    }


def _message(seed: SeedRow) -> Row:
    return {
        "id": uuid7(),
        "thread_id": seed.parent("threads"),
        "position": next(_positions),
        "role": "user",
        "author_user_id": seed.user,
        "author_bot_id": seed.parent("bots"),
        "run_id": seed.parent("runs"),
        "parts": '[{"type":"text","text":"hello"}]',
    }


def _handoff_message(seed: SeedRow) -> list[Row]:
    # A handoff note is the other shape a message row has: written by a bot in a main thread.
    thread_id = seed.parent("threads")
    bot_id = seed.parent("bots")
    parts = json.dumps(
        [
            {
                "type": "handoff",
                "child_run_id": str(uuid7()),
                "from_bot_id": str(bot_id),
                "from_bot_name": "Asking bot",
                "to_bot_id": str(bot_id),
                "delegation_thread_id": str(thread_id),
                "task": "A private task",
                "outcome": "done",
                "answer": "A private answer",
                "answer_cut": False,
            }
        ]
    )
    return [
        {
            "id": uuid7(),
            "thread_id": thread_id,
            "position": next(_positions),
            "role": "assistant",
            "author_bot_id": bot_id,
            "run_id": seed.parent("runs"),
            "parts": parts,
        }
    ]


def _run(seed: SeedRow) -> Row:
    run_id = uuid7()
    return {
        "id": run_id,
        "board_project_id": seed.parent("board_cards", "project_id"),
        "board_number": seed.parent("board_cards", "number"),
        "board_revision": 1,
        "thread_id": uuid7(),
        "bot_id": seed.parent("bots"),
        "principal_user_id": seed.user,
        "trigger": "message",
        "root_run_id": run_id,
        "depth": 0,
        "status": "completed",
        "tainted": False,
        "attempt": 0,
        "last_event_seq": 0,
    }


def _bot_rule_for_all_bots(seed: SeedRow) -> list[Row]:
    # A rule for all bots is the other shape a rule row has: no bot, locked.
    return [
        {
            "id": uuid7(),
            "bot_id": None,
            "name": "Sample rule for all bots",
            "enabled": True,
            "position": 0,
            "checkpoint": "before_reply",
            "effect": "block",
            "locked": True,
            "created_by_user_id": seed.user,
        }
    ]


def _stored_file(seed: SeedRow) -> Row:
    row: Row = {
        "id": uuid7(),
        "storage_key": unique("key"),
        "name": "notes.txt",
        "content_type": "text/plain",
        "size": 1,
        "sha256": "0" * 64,
        "created_by_user_id": seed.user,
        "created_by_bot_id": seed.parent("bots"),
    }
    project_space = seed.parent_space_id("projects")
    if project_space is not None and project_space != seed.placement.space_id:
        row["project_id"] = seed.parent("projects")
    else:
        row["thread_id"] = seed.parent("threads")
        row["message_id"] = uuid7()
    return row


def _vector_source(seed: SeedRow) -> Row:
    # A row has one source. When the suite gives one from another space, that is the one to name.
    for table, column in (("messages", "message_id"), ("knowledge_pages", "page_id")):
        if seed.parent_space_id(table) not in (None, seed.placement.space_id):
            return {column: seed.parent(table)}
    return {"memory_id": seed.parent("memories")}


def _search_entry(seed: SeedRow) -> Row:
    # A file's entry: a seeded message already has its own, which the trigger wrote.
    file_id = uuid7()
    return {
        "id": file_id,
        "thread_id": seed.parent("threads"),
        "kind": "file",
        "file_id": file_id,
        "created_at": now(),
        "document": "'notes':1",
    }


def _pending_file_deletion(seed: SeedRow) -> Row:
    deletion_id = uuid7()
    assert seed.placement.space_id is not None
    return {
        "id": deletion_id,
        "project_id": uuid7(),
        # FileStorageKeys.For(space, id): both ids as 32 hex digits.
        "storage_key": f"{seed.placement.space_id.hex}/{deletion_id.hex}",
        "size": 1,
    }


def _rule_suggestion(seed: SeedRow) -> Row:
    # The suite seeds the message and the thread apart. A probe aimed at another space's thread
    # keeps that thread, so the foreign key is what refuses the row. Declined, not waiting: one
    # waiting suggestion per thread is unique, and the suite inserts a second row.
    if seed.parent_space_id("threads") != seed.placement.space_id:
        thread_id = seed.parent("threads")
    else:
        thread_id = seed.parent_of("messages", "threads")
    return {
        "id": uuid7(),
        "thread_id": thread_id,
        "message_id": seed.parent("messages"),
        "bot_id": seed.parent("bots"),
        "user_id": seed.user,
        "statement": "Always ask me before sending an email.",
        "statement_key": "a" * 64,
        "checkpoint": "before_tool",
        "effect": "ask",
        "tool_scope": "changes",
        "status": "declined",
    }


async def _insert_memory_index(
    harness: Harness, session: Session, table: Table, placement: Placement, values: Row
) -> Key:
    # A space has one. A row that needs it a second time takes the one that is there.
    if await session.count(f"SELECT count(*) FROM {table.quoted}"):  # noqa: S608 - a catalog name
        return {"space_id": placement.space_id}
    return await harness.insert(session, table, values)


async def _insert_connector(
    harness: Harness, session: Session, table: Table, placement: Placement, values: Row
) -> Key:
    # A connector requires a membership for its audience user in the same space.
    await session.execute(
        "INSERT INTO memberships (id, space_id, user_id, role) VALUES ($1, $2, $3, 'member') "
        "ON CONFLICT (space_id, user_id) DO NOTHING",
        uuid7(),
        placement.space_id,
        values["audience_user_id"],
    )
    return await harness.insert(session, table, values)


async def _insert_pending_upload_deletion(
    harness: Harness, session: Session, table: Table, placement: Placement, values: Row
) -> Key:
    # Rows are produced only by the trigger on deleting an unsent upload: exercise that path.
    del table, values
    files = harness.table("files")
    source = await harness.seed_in(session, files, placement)
    await session.execute(
        "UPDATE files SET message_id = NULL, created_by_bot_id = NULL WHERE id = $1",
        source.key["id"],
    )
    deleted = await harness.delete_row(session, files, source)
    if deleted != 1:
        raise AssertionError("Deleting the source upload did not create a pending upload deletion.")
    return source.key


S = Ownership.SPACE
A = Ownership.AUDIENCE
U = Ownership.USER

# The kinds of watched_sources in turn.
_WATCHED_KINDS = itertools.cycle(("calendar", "mail"))

SEEDERS: Mapping[str, Seeder] = {
    "file_destinations": Seeder(S, lambda seed: {"id": uuid7(), "configuration": b"x"}),
    "file_locations": Seeder(
        S, lambda seed: {"id": uuid7(), "destination_id": seed.parent("file_destinations")}
    ),
    # --- Space and members ---
    "memberships": Seeder(
        S,
        lambda seed: {"id": uuid7(), "user_id": seed.fresh_user, "role": "member"},
        needs_user=True,
    ),
    "space_instructions": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("block"),
            "text": "Sample house rule.",
            "position": 0,
        },
    ),
    "audit_log": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "actor_kind": "user",
            "actor_id": seed.user,
            "action": "example.action",
        },
    ),
    "projects": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("project"),
            "instructions": "",
            "knowledge_base_id": seed.parent("knowledge_bases"),
        },
    ),
    "board_sources": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "project_id": seed.parent("projects"),
            "account_id": seed.parent("git_accounts"),
            "host": "fixture",
            "review_member": seed.parent("memberships"),
            "review_bot": seed.parent("bots"),
            "installation": unique("account"),
            "repository": unique("repository"),
            "name": "sample",
        },
    ),
    "board_events": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "source_id": seed.parent("board_sources"),
            "kind": "commit",
            "object_key": unique("object"),
            "head": unique("revision"),
            "happened": datetime.now(UTC),
        },
    ),
    "board_cards": Seeder(
        S,
        board_card,
        extra_rows=lambda seed: [
            {
                "project_id": seed.parent("projects"),
                "number": 2,
                "request_id": uuid7(),
                "creator": seed.user,
                "title": unique("card"),
                "bot_id": seed.parent("bots"),
            }
        ],
    ),
    "board_links": Seeder(
        S,
        lambda seed: {
            "project_id": seed.parent("board_cards", "project_id"),
            "child": seed.parent("board_cards", "number"),
            "parent": 2,
        },
    ),
    "board_comments": Seeder(
        S,
        lambda seed: {
            "project_id": seed.parent("board_cards", "project_id"),
            "number": seed.parent("board_cards", "number"),
            "id": uuid7(),
            "author": seed.user,
            "body": unique("comment"),
        },
    ),
    # --- Knowledge ---
    "knowledge_bases": Seeder(
        S,
        lambda seed: {"id": uuid7(), "bot_id": seed.parent("bots")},
        # The other shape: a base with a name of its own, which no bot owns.
        extra_rows=lambda seed: [{"id": uuid7(), "name": unique("base")}],
    ),
    "knowledge_base_bots": Seeder(
        S,
        lambda seed: {
            "base_id": seed.parent("knowledge_bases"),
            "bot_id": seed.parent("bots"),
        },
    ),
    "knowledge_pages": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "base_id": seed.parent("knowledge_bases"),
            "path": unique("page"),
            "title": "Sample page",
            "text": "Sample words.",
        },
    ),
    "knowledge_links": Seeder(
        S,
        lambda seed: {"page_id": seed.parent("knowledge_pages"), "target": unique("page")},
    ),
    "knowledge_changes": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "base_id": seed.parent("knowledge_bases"),
            "number": next(_positions),
            "page_id": uuid7(),
            "operation_id": uuid7(),
            "kind": "created",
            "path": "sample",
            "title": "Sample page",
            "user_id": seed.user,
        },
    ),
    # --- Bots ---
    "bots": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("bot"),
            "handle": unique("handle"),
            "description_for_bots": "",
            "instructions": "",
            "model_connection_id": seed.parent("model_connections"),
            "model": "test-model",
            "sandbox_policy": "none",
            "status": "active",
            "depth": 0,
        },
    ),
    "bot_ancestors": Seeder(
        S,
        lambda seed: {
            "ancestor_bot_id": seed.parent("bots"),
            "descendant_bot_id": seed.parent("bots"),
            "distance": 0,
        },
    ),
    "bot_sandbox_shares": Seeder(
        S,
        lambda seed: {"bot_id": seed.parent("bots"), "shared_with_bot_id": seed.parent("bots")},
    ),
    # Space-owned: its audience_user_id is pinned to everyone, for the composite key to secrets.
    "bot_schedules": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "owner_user_id": seed.user,
            "trigger": "call",
            "cron": "",
            "time_zone": "",
            "call_key": unique("call"),
            "call_auth": "{}",
            "call_signing_secret_id": seed.parent("secrets"),
            "prompt": "Summarize the day.",
            "thread_mode": "new_thread",
            "enabled": True,
        },
    ),
    "routine_deliveries": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "schedule_id": seed.parent("bot_schedules"),
            "delivery_id": unique("delivery"),
            "outcome": "started",
        },
    ),
    "tool_grants": Seeder(
        S,
        lambda seed: {
            "bot_id": seed.parent("bots"),
            "tool_id": seed.parent("tools"),
            "effect": "allow",
            "review_state": "current",
            "granted_by_bot_id": seed.parent("bots"),
            "granted_by_user_id": seed.user,
        },
    ),
    "bot_rules": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "name": "Ask before anything that writes",
            "enabled": True,
            "position": 0,
            "checkpoint": "before_tool",
            "effect": "ask",
            "created_by_user_id": seed.user,
        },
        extra_rows=_bot_rule_for_all_bots,
    ),
    "extension_installs": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "package_id": unique("sample.extension"),
            "name": "Sample extension",
            "description": "",
            "content_hash": "0" * 64,
            "tool_connection_id": seed.parent("tool_connections"),
            "installed_by_user_id": seed.user,
            "installed_at": datetime(1970, 1, 1, tzinfo=UTC),
        },
    ),
    "skills": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("skill"),
            "description": "A sample skill.",
            "document": "---\nname: sample\ndescription: A sample skill.\n---\n\nSteps.\n",
            "content_hash": "0" * 64,
            "source": "bot",
            "trust": "untrusted",
            "proposed_by_bot_id": seed.parent("bots"),
        },
    ),
    "bot_skills": Seeder(
        S,
        lambda seed: {"bot_id": seed.parent("bots"), "skill_id": seed.parent("skills")},
    ),
    "look_jobs": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "started_by_user_id": seed.user,
            "status": "Working",
            "step": "Waiting",
            "description": "A sample character.",
            "owns_source": False,
        },
    ),
    "person_initiative": Seeder(
        A, lambda seed: {"lead_bot_id": seed.parent("bots")}, one_person=True
    ),
    "person_plans": Seeder(A, lambda seed: {}, one_person=True),
    "work_captures": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "body": "Sample capture",
            "request_id": uuid7(),
            "shaped_project_id": seed.parent("projects"),
        },
        one_person=True,
    ),
    "watched_sources": Seeder(
        A,
        # A person has one row of each kind, and the suite gives one person two rows.
        lambda seed: {"kind": next(_WATCHED_KINDS)},
        one_person=True,
    ),
    "awareness_items": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "kind": "promise",
            "title": "Sample matter",
            "noticed_by_bot_id": seed.parent("bots"),
        },
        one_person=True,
    ),
    "awareness_events": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "source": "sample",
            "kind": "changed",
            "dedupe_key": str(uuid7()),
            "bot_id": seed.parent("bots"),
            "run_id": seed.parent("runs"),
            "occurred_at": datetime.now(UTC),
        },
        one_person=True,
    ),
    "awareness_log": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "item_id": seed.parent("awareness_items"),
            "bot_id": seed.parent("bots"),
            "run_id": seed.parent("runs"),
            "reason": "sample",
        },
        one_person=True,
    ),
    "dreams": Seeder(
        A,
        # Discarded, not waiting: one waiting row per bot and person is unique, and the suite
        # inserts a second row.
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "thread_id": uuid7(),
            "status": "discarded",
            "decided_at": now(),
        },
        one_person=True,
    ),
    "initiative_outreach": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "kind": "heads_up",
            "text": "Your review is at ten.",
            "fingerprint": "a" * 64,
            "item_id": seed.parent("awareness_items"),
        },
        one_person=True,
    ),
    "bot_pins": Seeder(A, lambda seed: {"bot_id": seed.parent("bots")}, one_person=True),
    "bot_push_mutes": Seeder(A, lambda seed: {"bot_id": seed.parent("bots"), "muted_at": now()}),
    "allow_all_windows": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "kind": "hour_1",
            "ends_at": now() + timedelta(hours=1),
            "started_at": now(),
            "started_from": "bot",
        },
        one_person=True,
    ),
    # --- Conversations ---
    "threads": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "project_id": seed.parent("projects"),
            "owner_user_id": seed.user,
            "origin": "chat",
        },
    ),
    "messages": Seeder(A, _message, extra_rows=_handoff_message),
    "message_send_keys": Seeder(
        A,
        lambda seed: {
            "thread_id": uuid7(),
            "request_key": uuid7(),
            "payload_hash": bytes(32),
            "message_id": uuid7(),
            "run_id": seed.parent("runs"),
        },
        one_person=True,
    ),
    "search_entries": Seeder(A, _search_entry),
    "recent_searches": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "query": "Quarterly report",
            "normalized_query": unique("quarterly report"),
        },
        one_person=True,
    ),
    "runs": Seeder(S, _run),
    "run_events": Seeder(
        A,
        lambda seed: {
            "root_run_id": seed.parent("runs"),
            "seq": 1,
            "run_id": seed.parent("runs"),
            "thread_id": seed.parent("threads"),
            "type": "run.queued",
        },
    ),
    "tool_calls": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "run_id": seed.parent("runs"),
            "thread_id": seed.parent("threads"),
            "tool_id": seed.parent("tools"),
            "tool_name": "example",
            "status": "running",
            "is_error": False,
            "decided_by_user_id": seed.user,
            "child_run_id": seed.parent("runs"),
            "sandbox_id": seed.parent("sandboxes"),
        },
    ),
    "usage_records": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "run_id": seed.parent("runs"),
            "root_run_id": seed.parent("runs"),
            "bot_id": seed.parent("bots"),
            "model_connection_id": seed.parent("model_connections"),
            "model": "test-model",
            "input_tokens": 10,
            "output_tokens": 5,
            "cached_tokens": 0,
            "cost": Decimal("0.01"),
            "currency": "USD",
        },
        # What a memory service spends has no bot and no run.
        extra_rows=lambda seed: [
            {
                "id": uuid7(),
                "model_connection_id": seed.parent("model_connections"),
                "model": "test-model",
                "input_tokens": 10,
                "output_tokens": 0,
                "cached_tokens": 0,
                "currency": "USD",
                "purpose": "memory",
            }
        ],
    ),
    "agent_sessions": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "thread_id": seed.parent("threads"),
            "bot_id": seed.parent("bots"),
            "framework_version": "test",
        },
    ),
    "thread_reads": Seeder(
        A,
        lambda seed: {"thread_id": uuid7(), "seen_through_position": 0, "seen_at": now()},
    ),
    "message_reactions": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "thread_id": seed.parent_of("messages", "threads"),
            "message_id": seed.parent("messages"),
            "reactor_user_id": seed.user,
            "key": "bad" if seed.placement.audience == EVERYONE_ID else "good",
        },
    ),
    "rule_suggestions": Seeder(A, _rule_suggestion),
    "skill_proposals": Seeder(
        A,
        # Discarded, not waiting: one waiting proposal per thread is unique, and the suite inserts
        # a second row.
        lambda seed: {
            "id": uuid7(),
            "thread_id": seed.parent("threads"),
            "bot_id": seed.parent("bots"),
            "run_id": seed.parent("runs"),
            "skill_id": seed.parent("skills"),
            "kind": "problem",
            "status": "discarded",
            "message_ids": [uuid7()],
            "before_document": "---\nname: sample\ndescription: A sample skill.\n---\n\nSteps.\n",
            "before_trust": "trusted",
            "before_hash": "0" * 64,
        },
    ),
    "memories": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "text": "Prefers short answers.",
            "written_by_bot_id": seed.parent("bots"),
            "source_thread_id": uuid7(),
            "source_message_id": uuid7(),
        },
        # The other shape: a note the person wrote for every bot of theirs, which names no bot.
        extra_rows=lambda seed: [
            {"id": uuid7(), "text": "Lives in Lisbon.", "written_by_user_id": seed.user}
        ],
    ),
    "memory_indexes": Seeder(
        S,
        lambda seed: {
            "model_connection_id": seed.parent("model_connections"),
            "model": "local-embedder",
        },
        insert=_insert_memory_index,
    ),
    # A trigger already wrote passage 0 of a seeded note and a seeded page.
    "memory_vectors": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            **_vector_source(seed),
            "said_at": now(),
            "passage": next(_positions),
            "text_length": 5,
            "model": "local-embedder",
            "dimensions": 2,
            "embedding": [0.5, 0.25],
        },
        # The other shape: a passage of a knowledge page.
        extra_rows=lambda seed: [
            {
                "id": uuid7(),
                "page_id": seed.parent("knowledge_pages"),
                "said_at": now(),
                "passage": next(_positions),
            }
        ],
    ),
    "memory_forget_requests": Seeder(
        S, lambda seed: {"id": uuid7(), "kind": "person", "person_id": seed.user}
    ),
    "memory_service_status": Seeder(S, lambda _: {"failed_at": now()}),
    # --- Connections ---
    "model_connections": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("connection"),
            "kind": "openai_compatible",
            "auth_kind": "api_key",
            "credential_scope": "space",
            "status": "ready",
        },
    ),
    "model_catalog": Seeder(
        S,
        lambda seed: {
            "model_connection_id": seed.parent("model_connections"),
            "model": unique("model"),
            "display_name": "Test model",
            "operator_capabilities": '{"vision":true,"context_tokens":32000}',
            "operator_pricing": '{"input_per_million":1.5,"currency":"USD"}',
            "state": "available",
            "last_seen_at": now(),
        },
    ),
    "memory_models": Seeder(S, _memory_model),
    "model_connection_credentials": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "model_connection_id": seed.parent("model_connections"),
            "secret_id": uuid7(),
            "status": "active",
        },
        one_person=True,
    ),
    "model_favorites": Seeder(
        A,
        lambda seed: {
            "model_connection_id": seed.parent("model_connections"),
            "model": unique("model"),
        },
        one_person=True,
    ),
    "tool_connections": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("server"),
            "slug": unique("server"),
            "url": "https://tools.example.test/mcp",
            "transport": "streamable_http",
            "auth_kind": "none",
            "credential_scope": "space",
            "trust": "untrusted",
            "status": "ready",
            "protocol_mode": "automatic",
        },
    ),
    "tool_connection_documents": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "tool_connection_id": seed.parent("tool_connections"),
            "document": '{"openapi":"3.0.0","info":{"title":"Docs"},"paths":{}}',
            "content_hash": "0" * 64,
            "operations": "[]",
        },
    ),
    "tool_connection_credentials": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "tool_connection_id": seed.parent("tool_connections"),
            "secret_id": seed.parent("secrets"),
            "status": "active",
        },
    ),
    "oauth_flows": Seeder(
        A,
        lambda seed: {
            "state_hash": unique("state"),
            "tool_connection_id": seed.parent("tool_connections"),
            "expires_at": now() + timedelta(minutes=10),
        },
    ),
    "tools": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "source_kind": "mcp",
            "tool_connection_id": seed.parent("tool_connections"),
            "name": unique("tool"),
            "description": "",
            "definition_hash": unique("hash"),
            "sensitivity": "read",
            "state": "available",
            "first_seen_at": now(),
            "last_seen_at": now(),
        },
    ),
    "decision_connections": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "kind": "systemone_compatible",
            "address": "https://judge.example.test/api/systemone",
            "model": unique("model"),
            "status": "ready",
        },
    ),
    "phone_connections": Seeder(
        S, lambda seed: {"id": uuid7(), "kind": unique("phone"), "status": "ready"}
    ),
    "phone_calls": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "bot_id": seed.parent("bots"),
            "thread_id": seed.parent("threads"),
            "run_id": seed.parent("runs"),
            "principal_user_id": seed.user,
            "provider_kind": "fake",
            "provider_call_id": unique("call"),
            "phone_number": "+15555550100",
            "task_summary": "Confirm the appointment.",
            "status": "queued",
        },
    ),
    "git_accounts": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "host": "github",
            "external_id": unique("installation"),
            "login": unique("o"),
            "kind": "organization",
            "connected_by_user_id": seed.user,
        },
    ),
    "git_access": Seeder(
        S,
        lambda seed: {
            "git_account_id": seed.parent("git_accounts"),
            "bot_id": seed.parent("bots"),
            "access": "read",
            "repositories": ["sample-repository"],
            "granted_by_user_id": seed.user,
        },
    ),
    # --- Computers (connectors) ---
    "connectors": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "name": unique("laptop"),
            "platform": "linux",
            "version": "1.0.0",
            "folders": '[{"name":"site","path":"/home/sam/site"}]',
            "agents": '["sample-agent"]',
            "allow_routines": False,
            "allow_shared": False,
            "paired_at": now(),
            "credential_stamp": uuid7(),
            "last_seen_at": now(),
        },
        one_person=True,
        insert=_insert_connector,
        key_parents=("memberships",),
    ),
    "connector_jobs": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "connector_id": seed.parent("connectors"),
            "tool_call_id": uuid7(),
            "kind": "run",
            "request": '{"command":"echo hi","folder":"/home/sam/site"}',
            "status": "queued",
            "unattended": False,
            "shared": False,
        },
        one_person=True,
    ),
    "connector_thread_approvals": Seeder(
        A,
        lambda seed: {
            "connector_id": seed.parent("connectors"),
            "thread_id": uuid7(),
            "bot_id": uuid7(),
            "scope": "screen",
            "approved_by": seed.user,
            "approved_shared": False,
        },
        one_person=True,
    ),
    "connector_bots": Seeder(
        A,
        lambda seed: {"connector_id": seed.parent("connectors"), "bot_id": seed.parent("bots")},
        one_person=True,
    ),
    # --- Storage, secrets, sandboxes ---
    "sandboxes": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "owner_bot_id": seed.parent("bots"),
            "policy": "private",
            "provider": "test",
            "provider_sandbox_id": unique("sandbox"),
            "state": "creating",
            "applied_network": '{"access":"allowlist","allowed_hosts":["example.com"]}',
            "paused_by_person_at": now(),
        },
    ),
    "sandbox_pointer_holds": Seeder(
        S,
        lambda seed: {
            "sandbox_id": seed.parent("sandboxes"),
            "button": "left",
            "user_id": seed.user,
            "session_id": uuid7(),
        },
    ),
    "sandbox_screen_controls": Seeder(
        S,
        lambda seed: {
            "sandbox_id": seed.parent("sandboxes"),
            "user_id": seed.user,
            "session_id": uuid7(),
            "viewer_id": uuid7(),
            "expires_at": now() + timedelta(seconds=20),
        },
    ),
    "outputs": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "thread_id": seed.parent("threads"),
            "bot_id": seed.parent("bots"),
            "name": unique("page"),
            "title": "Sample page",
            "kind": "markdown",
            "kept": True,
            "current_version": 1,
        },
    ),
    "output_versions": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "output_id": seed.parent("outputs"),
            "version": 1,
            "body": '{"kind":"markdown","title":"Sample page","text":"Sample words."}',
            "reads": "[]",
        },
    ),
    "files": Seeder(A, _stored_file),
    "file_byte_reservations": Seeder(S, lambda seed: {"id": uuid7(), "bytes": 1}),
    "pending_file_deletions": Seeder(S, _pending_file_deletion),
    "pending_upload_deletions": Seeder(
        A, lambda seed: {"id": uuid7()}, insert=_insert_pending_upload_deletion
    ),
    "secrets": Seeder(
        A,
        lambda seed: {
            "id": uuid7(),
            "kind": "model_key",
            "ciphertext": b"\x01\x02\x03",
            "created_by_user_id": seed.user,
        },
    ),
    "sandbox_secrets": Seeder(
        S,
        lambda seed: {
            "id": uuid7(),
            "name": unique("SAMPLE_TOKEN").upper().replace("-", "_"),
            "description": "",
            "mode": "brokered",
            "hosts": ["api.example.com"],
            "allow_in_query": False,
            "allow_in_body": False,
            "scope": "project",
            "project_id": seed.parent("projects"),
            "secret_id": uuid7(),
            "created_by_user_id": seed.user,
        },
    ),
    "sandbox_secret_bots": Seeder(
        S,
        lambda seed: {
            "sandbox_secret_id": seed.parent("sandbox_secrets"),
            "bot_id": seed.parent("bots"),
            "name": unique("SAMPLE_TOKEN").upper().replace("-", "_"),
        },
    ),
    # --- A person's own rows, in every space ---
    "expo_push_registrations": Seeder(
        U,
        lambda seed: {
            "id": uuid7(),
            "installation_id": uuid7(),
            "token": f"ExponentPushToken[{unique('expo')}]",
            "created_at": now(),
            "updated_at": now(),
        },
    ),
    "push_subscriptions": Seeder(
        U,
        lambda seed: {
            "id": uuid7(),
            "endpoint": f"https://push.example/{unique('device')}",
            "public_key": "BPublicKeyOfASeededDevice",
            "auth_secret": "seeded-auth",
            "created_at": now(),
        },
    ),
    "user_appearance": Seeder(
        U,
        lambda seed: {
            "theme_id": "night-yard",
            "mode": "black",
            "accent": "blue",
            "updated_at": now(),
        },
    ),
    "user_output_styles": Seeder(
        U, lambda seed: {"text": "Sample style: keep it brief.", "updated_at": now()}
    ),
    "user_claims": Seeder(U, lambda seed: {"claim_type": unique("type"), "claim_value": "value"}),
    "user_logins": Seeder(
        U,
        lambda seed: {
            "login_provider": "example",
            "provider_key": unique("key"),
            "provider_display_name": "Example",
        },
    ),
    "user_sessions": Seeder(
        U, lambda seed: {"id": uuid7(), "created_at": now(), "last_seen_at": now()}
    ),
    "user_tokens": Seeder(
        U, lambda seed: {"login_provider": "example", "name": unique("token"), "value": "value"}
    ),
}
