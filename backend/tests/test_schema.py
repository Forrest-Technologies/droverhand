from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from conftest import connect_test_database

from drover import schema
from drover.data import MigrationVerdict, read_migration_state
from drover.schema import MIGRATION_IDS, PYTHON_MIGRATIONS, configure_database, migrate


def test_history_is_ordered_and_disjoint_from_python_migrations() -> None:
    assert len(MIGRATION_IDS) == 106
    assert list(MIGRATION_IDS) == sorted(MIGRATION_IDS)
    assert not set(PYTHON_MIGRATIONS) & set(MIGRATION_IDS)


async def test_reapply_and_reject_unknown_history(database: asyncpg.Connection) -> None:
    with pytest.raises(PermissionError):
        await migrate(database)
    await database.execute("SET ROLE drover_owner")
    try:
        await migrate(database)
        assert await database.fetchval('SELECT count(*) FROM "__EFMigrationsHistory"') == len(
            MIGRATION_IDS
        )
        await database.execute(
            """INSERT INTO "__EFMigrationsHistory" VALUES ('20990101000000_Future', 'test')"""
        )
        with pytest.raises(RuntimeError, match="Unknown"):
            await migrate(database)
    finally:
        await database.execute("RESET ROLE")


async def test_the_runs_of_a_thread_are_read_through_an_index(
    database: asyncpg.Connection,
) -> None:
    # The thread list reads runs by thread three times per thread. Without this index each read
    # scanned the space's runs (37 s for 2,000 threads among 260k runs; 150 ms with it).
    definition = await database.fetchval(
        "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "WHERE i.indexrelid='ix_runs_space_id_thread_id'::regclass AND i.indisvalid"
    )
    assert definition is not None
    assert definition.endswith("USING btree (space_id, thread_id)")


async def test_the_newest_message_of_a_conversation_is_read_through_an_index(
    database: asyncpg.Connection,
) -> None:
    # A planning pass's change check (NEWEST_MESSAGE); 20.8 ms to 0.25 ms at 42,000 messages.
    definition = await database.fetchval(
        "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "WHERE i.indexrelid='ix_messages_space_id_thread_id_created_at'::regclass AND i.indisvalid"
    )
    assert definition is not None
    assert definition.endswith(
        "USING btree (space_id, thread_id, created_at DESC) "
        'WHERE (("position" IS NOT NULL) AND (deleted_at IS NULL))'
    )


async def _shape(connection: asyncpg.Connection) -> dict[str, Any]:
    row = await connection.fetchrow(_SHAPE)
    assert row is not None
    return dict(row)


def _dotnet_verdict(applied: str | None, newest: str) -> str:
    """MigrationState.Verdict (src/Drover.Engine/Status/MigrationState.cs), word for word."""
    if applied is None:
        return "NoneApplied"
    if applied == newest:
        return "UpToDate"
    # string.CompareOrdinal: the ids are ASCII, so Python's comparison is the same.
    return "Ahead" if applied > newest else "Behind"


@asynccontextmanager
async def _empty_database() -> AsyncIterator[asyncpg.Connection]:
    name = "drover_py_schema_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            connection = await connect_test_database(name)
            try:
                await configure_database(connection)
                await connection.execute("SET ROLE drover_owner")
                yield connection
            finally:
                await connection.close()
        finally:
            await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    finally:
        await admin.close()


_SHAPE = """
SELECT (SELECT array_agg(migration_id ORDER BY migration_id) FROM "__EFMigrationsHistory") ef,
       (SELECT array_agg(migration_id ORDER BY migration_id) FROM sys.python_migrations) python,
       (SELECT array_agg(indexrelid::regclass::text || ' ' || indisvalid ORDER BY 1)
          FROM pg_index WHERE indrelid IN ('runs'::regclass, 'sandbox_pointer_holds'::regclass)) indexes,
       (SELECT array_agg(policyname ORDER BY 1) FROM pg_policies
         WHERE tablename = 'sandbox_pointer_holds') policies
"""


async def test_a_database_the_python_server_migrated_shows_the_other_server_exactly_its_own_history(
    database: asyncpg.Connection,
) -> None:
    newest = MIGRATION_IDS[-1]
    applied = await database.fetchval("SELECT sys.applied_migration()")
    history = await database.fetch('SELECT migration_id FROM "__EFMigrationsHistory"')

    assert applied == newest
    assert _dotnet_verdict(applied, newest) == "UpToDate"
    assert sorted(row["migration_id"] for row in history) == list(MIGRATION_IDS)
    assert {
        row["migration_id"]
        for row in await database.fetch("SELECT migration_id FROM sys.python_migrations")
    } == set(PYTHON_MIGRATIONS)
    state = await read_migration_state(database, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)
    assert state.verdict is MigrationVerdict.UP_TO_DATE


async def test_running_the_migrations_again_changes_nothing_and_each_python_step_can_rerun(
    database: asyncpg.Connection,
) -> None:
    await database.execute("SET ROLE drover_owner")
    try:
        before = await _shape(database)
        await migrate(database)
        # Every Python statement again, as a later Drover.Data migration that made the same
        # objects would leave the database: nothing fails and nothing changes.
        for step in schema._PYTHON_STEPS:
            for sql in step.statements:
                await database.execute(sql)
        after = await _shape(database)
    finally:
        await database.execute("RESET ROLE")

    assert after == before
    assert "ix_runs_space_id_thread_id true" in before["indexes"]
    assert before["policies"] == ["space_isolation"]


async def test_a_database_only_the_other_server_migrated_upgrades_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _empty_database() as connection:
        with monkeypatch.context() as other_server:
            other_server.setattr(schema, "_PYTHON_STEPS", ())
            await migrate(connection)
        await connection.execute("DROP TABLE sys.python_migrations")
        # The other server built the same index itself, before this server ever ran.
        await connection.execute(
            "CREATE INDEX ix_runs_space_id_thread_id ON runs (space_id, thread_id)"
        )
        await connection.execute("RESET ROLE")
        state = await read_migration_state(connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)
        assert state.verdict is MigrationVerdict.BEHIND
        await connection.execute("SET ROLE drover_owner")

        await migrate(connection)
        shape = await _shape(connection)
        await connection.execute("RESET ROLE")
        state = await read_migration_state(connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)

    assert shape["ef"] == list(MIGRATION_IDS)
    assert shape["python"] == sorted(PYTHON_MIGRATIONS)
    assert "ix_runs_space_id_thread_id true" in shape["indexes"]
    assert state.verdict is MigrationVerdict.UP_TO_DATE


async def test_files_shared_before_series_existed_become_their_own_first_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    earlier = PYTHON_MIGRATIONS.index("20261225130000_FileSeries")
    files = {uuid4(): uuid4(), uuid4(): uuid4()}
    async with _empty_database() as connection:
        with monkeypatch.context() as earlier_build:
            earlier_build.setattr(schema, "_PYTHON_STEPS", schema._PYTHON_STEPS[:earlier])
            await migrate(connection)
        await connection.execute("RESET ROLE")
        # Only the file rows matter here, so their spaces and people are not made.
        await connection.execute("SET session_replication_role = replica")
        await connection.executemany(
            """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,
                                 sha256,created_at)
               VALUES($1,$2,$3,$4,'notes.txt','text/plain',4,$5,now())""",
            [
                (file, space, uuid4(), f"{space.hex}/{file.hex}", "d" * 64)
                for file, space in files.items()
            ],
        )
        await connection.execute("RESET session_replication_role")
        await connection.execute("SET ROLE drover_owner")

        await migrate(connection)
        await connection.execute("RESET ROLE")
        rows = await connection.fetch("SELECT id, series_id, version FROM files")
        forced = await connection.fetchval(
            "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='files'::regclass"
        )

    assert {(row["id"], row["series_id"], row["version"]) for row in rows} == {
        (file, file, 1) for file in files
    }
    assert forced


async def test_python_ids_an_earlier_build_wrote_to_the_ef_history_move_to_their_own_table(
    database: asyncpg.Connection,
) -> None:
    await database.execute("SET ROLE drover_owner")
    try:
        await database.execute("DELETE FROM sys.python_migrations")
        await database.executemany(
            """INSERT INTO "__EFMigrationsHistory" VALUES ($1, '11.0.1')""",
            [(name,) for name in PYTHON_MIGRATIONS],
        )
        # As an earlier build left it: the other server found itself behind a newer build.
        stale = await database.fetchval("SELECT sys.applied_migration()")
        assert _dotnet_verdict(stale, MIGRATION_IDS[-1]) == "Ahead"
        await migrate(database)
        shape = await _shape(database)
    finally:
        await database.execute("RESET ROLE")

    assert shape["ef"] == list(MIGRATION_IDS)
    assert shape["python"] == sorted(PYTHON_MIGRATIONS)
    assert (
        _dotnet_verdict(
            await database.fetchval("SELECT sys.applied_migration()"), MIGRATION_IDS[-1]
        )
        == "UpToDate"
    )


@pytest.mark.parametrize(
    ("python", "verdict"),
    [
        (frozenset(PYTHON_MIGRATIONS), MigrationVerdict.UP_TO_DATE),
        (frozenset(PYTHON_MIGRATIONS[:1]), MigrationVerdict.BEHIND),
        (frozenset({*PYTHON_MIGRATIONS, "20990101000000_Future"}), MigrationVerdict.AHEAD),
    ],
)
def test_the_python_history_is_compared_on_its_own(
    python: frozenset[str], verdict: MigrationVerdict
) -> None:
    from drover.data.migrations import MigrationState

    state = MigrationState(MIGRATION_IDS[-1], MIGRATION_IDS[-1], python, PYTHON_MIGRATIONS)
    assert state.verdict is verdict
    behind = MigrationState(MIGRATION_IDS[-2], MIGRATION_IDS[-1], python, PYTHON_MIGRATIONS)
    assert behind.verdict is MigrationVerdict.BEHIND


async def test_board_upgrade_window(
    database: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.data.migrations import BOARD_ADDITIONS, MigrationState

    baseline = tuple(name for name in PYTHON_MIGRATIONS if name not in BOARD_ADDITIONS)
    applied = frozenset(baseline) | BOARD_ADDITIONS

    def verdict(ids: frozenset[str]) -> MigrationVerdict:
        return MigrationState(MIGRATION_IDS[-1], MIGRATION_IDS[-1], ids, baseline).verdict

    monkeypatch.delenv("DROVER_BOARD_UPGRADE", raising=False)
    assert verdict(applied) == MigrationVerdict.AHEAD
    monkeypatch.setenv("DROVER_BOARD_UPGRADE", "1")
    assert verdict(applied) == MigrationVerdict.UP_TO_DATE
    assert verdict(applied - {baseline[-1]}) == MigrationVerdict.BEHIND
    assert verdict(applied | {"20990101000000_Future"}) == MigrationVerdict.AHEAD
    await database.execute("SET ROLE drover_owner")
    try:
        await database.executemany(
            "INSERT INTO sys.python_migrations VALUES ($1) ON CONFLICT DO NOTHING",
            [(name,) for name in BOARD_ADDITIONS],
        )
        await migrate(database)
        await database.execute("INSERT INTO sys.python_migrations VALUES ('20990101000000_Future')")
        with pytest.raises(RuntimeError, match="Unknown Python"):
            await migrate(database)
    finally:
        await database.execute("RESET ROLE")


async def test_boards_expand_a_populated_database_without_activating_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from isolation_harness import open_app_pool
    from test_crew_postgres import _seed

    from drover.data import DatabasePool, TenantContext, TenantScope
    from drover.data.migrations import BOARD_ADDITIONS
    from drover.worker.ledger import claim_next

    previous = tuple(
        step
        for step in schema._PYTHON_STEPS
        if step.name not in BOARD_ADDITIONS and step.name != "20270102120000_ProjectWorkLayer"
    )
    assert BOARD_ADDITIONS <= set(PYTHON_MIGRATIONS)
    async with _empty_database() as db:
        with monkeypatch.context() as before:
            before.setattr(schema, "_PYTHON_STEPS", previous)
            await migrate(db)
        await db.execute("RESET ROLE")
        seed = await _seed(db)
        project, run, thread = uuid4(), uuid4(), uuid4()
        await db.execute(
            "INSERT INTO projects(id,space_id,name,instructions) VALUES($1,$2,'Existing','Keep')",
            project,
            seed.space,
        )
        await db.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,project_id,last_activity_at)
                VALUES($1,$2,$3,$4,$3,'chat',$5,now())""",
            thread,
            seed.space,
            seed.owner,
            seed.caller,
            project,
        )
        await db.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
                depth,status,tainted,attempt,last_event_seq)
                VALUES($1,$2,$3,$4,$5,'message',$1,0,'queued',false,0,0)""",
            run,
            seed.space,
            thread,
            seed.caller,
            seed.owner,
        )
        await db.execute("SET ROLE drover_owner")
        boards_only = tuple(
            step for step in schema._PYTHON_STEPS if step.name != "20270102120000_ProjectWorkLayer"
        )
        with monkeypatch.context() as boards:
            boards.setattr(schema, "_PYTHON_STEPS", boards_only)
            await migrate(db)
        await db.execute("RESET ROLE")
        with monkeypatch.context() as window:
            window.setenv("DROVER_BOARD_UPGRADE", "1")
            bridge = await read_migration_state(
                db, MIGRATION_IDS[-1], python=tuple(step.name for step in previous)
            )
            assert bridge.verdict is MigrationVerdict.UP_TO_DATE
        await db.execute("SET ROLE drover_owner")
        await migrate(db)
        await migrate(db)
        await db.execute("RESET ROLE")
        state = await read_migration_state(db, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)
        assert state.verdict is MigrationVerdict.UP_TO_DATE
        assert await db.fetchval(
            """SELECT instructions='Keep' AND board_enabled IS NULL AND board_number=0
                FROM projects WHERE id=$1""",
            project,
        )
        assert await db.fetchval("SELECT bool_and(NOT show_project_boards) FROM memberships")
        assert not await db.fetchval("SELECT EXISTS(SELECT FROM tools WHERE name LIKE 'board.%')")
        assert not await db.fetchval("SELECT EXISTS(SELECT FROM board_sources)")
        pool = DatabasePool(await open_app_pool(await db.fetchval("SELECT current_database()")))
        try:
            async with db.transaction():
                await db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1,2176))", str(seed.space)
                )
                async with TenantScope(
                    pool.raw_pool, TenantContext(seed.space, seed.owner)
                ).begin() as work:
                    await work.connection.execute("SET LOCAL lock_timeout = '500ms'")
                    await work.connection.execute(
                        "UPDATE bots SET instructions='Changed' WHERE id=$1", seed.caller
                    )
                    await work.commit()
            claim = await claim_next(pool)
            assert claim and claim.thread == thread and claim.run == run and not claim.board_work
        finally:
            await pool.close()
        assert await db.fetchval(
            """SELECT status='running' AND board_number IS NULL AND NOT board_review
                AND cancel_requested_at IS NULL FROM runs WHERE id=$1""",
            run,
        )
        assert await db.fetchval(
            "SELECT convalidated FROM pg_constraint WHERE conname='fk_runs_board_card'"
        )


async def test_preview_keeps_board_data_without_opting_members_in(
    database: asyncpg.Connection,
) -> None:
    from test_crew_postgres import _seed

    seed = await _seed(database)
    project, source = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO projects(id,space_id,name,instructions,board_enabled,board_number)
           VALUES($1,$2,'Preview','',true,1)""",
        project,
        seed.space,
    )
    await database.execute(
        """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title)
           VALUES($1,$2,1,$3,$4,'Keep')""",
        seed.space,
        project,
        uuid4(),
        seed.owner,
    )
    await database.execute(
        """INSERT INTO board_sources(space_id,id,project_id,host,installation,repository,name)
           VALUES($1,$2,$3,'managed','existing','42','Keep')""",
        seed.space,
        source,
        project,
    )
    # Recreate the preview's schema and history in this test's disposable database.
    await database.execute("ALTER TABLE memberships DROP COLUMN show_project_boards")
    await database.execute(
        "DELETE FROM sys.python_migrations WHERE migration_id=ANY($1::text[])",
        [
            "20261226115000_BoardMemberIndex",
            "20261226131000_BoardRunIndexes",
            "20261226132000_BoardWorkGuards",
            "20261226151000_BoardReviewGuards",
        ],
    )
    await database.execute("SET ROLE drover_owner")
    try:
        await migrate(database)
        await migrate(database)
    finally:
        await database.execute("RESET ROLE")
    assert await database.fetchval("SELECT bool_and(NOT show_project_boards) FROM memberships")
    assert await database.fetchval(
        """SELECT p.board_enabled AND p.board_number=1 AND c.title='Keep' AND s.repository='42'
           FROM projects p JOIN board_cards c ON (p.space_id,p.id)=(c.space_id,c.project_id)
           JOIN board_sources s ON (p.space_id,p.id)=(s.space_id,s.project_id)
           WHERE p.id=$1 AND c.number=1 AND s.id=$2""",
        project,
        source,
    )


async def test_project_work_layer_rewrites_populated_boards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    from test_crew_postgres import _seed

    previous = tuple(
        step for step in schema._PYTHON_STEPS if step.name != "20270102120000_ProjectWorkLayer"
    )
    async with _empty_database() as db:
        with monkeypatch.context() as before:
            before.setattr(schema, "_PYTHON_STEPS", previous)
            await migrate(db)
        await db.execute("RESET ROLE")
        seed = await _seed(db)
        opened, disabled, quiet = uuid4(), uuid4(), uuid4()
        older = datetime.now(UTC) - timedelta(days=3)
        newer = datetime.now(UTC) - timedelta(hours=2)
        await db.execute(
            """INSERT INTO projects(id,space_id,name,instructions,board_enabled,board_number,created_at)
               VALUES($1,$3,'Open','',true,10,$4),($2,$3,'Off','',false,1,$4),
                     ($5,$3,'Quiet','',NULL,0,$4)""",
            opened,
            disabled,
            seed.space,
            older,
            quiet,
        )
        stages = ("backlog", "ready", "working", "review", "done", "dropped")
        for index, stage in enumerate(stages, start=1):
            blocked = "Waiting" if stage in {"backlog", "working"} else ""
            summary = "Shipped" if stage == "done" else ""
            await db.execute(
                """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title,
                       stage,blocked,summary,updated_at)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
                seed.space,
                opened,
                index,
                uuid4(),
                seed.owner,
                stage,
                stage,
                blocked,
                summary,
                newer,
            )
        await db.execute(
            """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title,stage)
               VALUES($1,$2,1,$3,$4,'Kept','ready')""",
            seed.space,
            disabled,
            uuid4(),
            seed.owner,
        )
        await db.execute(
            """INSERT INTO board_comments(space_id,project_id,number,id,author,body,created_at)
               VALUES($1,$2,1,$3,$4,'Note',$5)""",
            seed.space,
            opened,
            uuid4(),
            seed.owner,
            newer,
        )
        departed, gone = uuid4(), uuid4()
        await db.execute(
            """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
               security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
               VALUES($1,'gone','GONE','gone@crew.test','GONE@CREW.TEST',true,$2,$3,false,false,false,0)""",
            departed,
            uuid4().hex,
            uuid4().hex,
        )
        await db.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            gone,
            seed.space,
            departed,
        )
        for number, creator, stage in (
            (7, seed.member, "review"),
            (8, seed.owner, "review"),
            (9, seed.member, "review"),
            (10, departed, "review"),
        ):
            await db.execute(
                """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title,stage,updated_at)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8)""",
                seed.space,
                opened,
                number,
                uuid4(),
                creator,
                f"Review {number}",
                stage,
                newer,
            )
        run_thread, live_thread = uuid4(), uuid4()
        await db.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,project_id)
               VALUES($1,$3,$4,$5,$4,'chat',$6),($2,$3,$4,$5,$4,'chat',$6)""",
            run_thread,
            live_thread,
            seed.space,
            seed.member,
            seed.caller,
            opened,
        )
        run_id, live_id = uuid4(), uuid4()
        await db.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
               depth,status,tainted,attempt,last_event_seq,requires_call_approval,board_project_id,board_number,board_revision)
               VALUES($1,$3,$4,$5,$6,'message',$1,0,'completed',true,0,1,true,$7,7,1),
                     ($2,$3,$8,$5,$6,'message',$2,0,'running',true,0,1,true,$7,4,1)""",
            run_id,
            live_id,
            seed.space,
            run_thread,
            seed.caller,
            seed.member,
            opened,
            live_thread,
        )
        await db.execute(
            """INSERT INTO board_comments(space_id,project_id,number,id,author,body,created_at)
               VALUES($1,$2,8,$3,$4,'Looks good',$5)""",
            seed.space,
            opened,
            uuid4(),
            seed.member,
            newer,
        )
        await db.execute(
            """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
               VALUES($1,$2,'user',$3,'project.created','project',$4,'{}'),
                     ($5,$2,'user',$6,'project.updated','project',$4,'{}'),
                     ($7,$2,'user',$6,'board.requested','project',$4,'{}')""",
            uuid4(),
            seed.space,
            seed.owner,
            opened,
            uuid4(),
            seed.member,
            uuid4(),
        )
        call = uuid4()
        await db.execute(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
               arguments,status,is_error,model_call_id,approval_request_id,tool_definition_hash)
               VALUES($1,$2,$3,$4,$5,$6,'board.report','{}','pending_approval',false,'review','request','board')""",
            call,
            seed.space,
            seed.member,
            live_id,
            live_thread,
            seed.tool,
        )
        await db.execute("DELETE FROM memberships WHERE id=$1", gone)
        private, shared, stored = uuid4(), uuid4(), uuid4()
        private_moved = datetime.now(UTC)
        await db.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,project_id,last_activity_at)
               VALUES($1,$3,$4,$5,$4,'chat',$6,$7),($2,$3,sys.everyone(),$5,$4,'chat',$6,$8)""",
            private,
            shared,
            seed.space,
            seed.owner,
            seed.caller,
            opened,
            private_moved,
            newer,
        )
        await db.execute("SET session_replication_role = replica")
        await db.execute(
            """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
                   created_at,project_id,series_id)
               VALUES($1,$2,sys.everyone(),$3,'notes.txt','text/plain',4,$4,$5,$6,$1)""",
            stored,
            seed.space,
            f"{seed.space.hex}/{stored.hex}",
            "a" * 64,
            newer,
            opened,
        )
        await db.execute("RESET session_replication_role")
        await db.execute("SET ROLE drover_owner")
        await migrate(db)
        await migrate(db)
        await db.execute("RESET ROLE")
        rows = {
            row["number"]: row
            for row in await db.fetch(
                "SELECT * FROM board_cards WHERE project_id=$1 ORDER BY number", opened
            )
        }
        assert rows[1]["stage"] == "blocked" and rows[1]["resume_stage"] == "planned"
        assert rows[2]["stage"] == "planned" and rows[2]["blocked"] == ""
        assert rows[3]["stage"] == "blocked" and rows[3]["resume_stage"] == "working"
        assert rows[4]["stage"] == "working" and rows[4]["needs_review"]
        assert rows[4]["review_user_id"] == seed.member
        assert rows[5]["stage"] == "complete" and rows[5]["summary"] == "Shipped"
        assert rows[6]["stage"] == "dropped" and rows[6]["summary"] == ""
        assert rows[7]["review_user_id"] == seed.member
        assert rows[8]["review_user_id"] == seed.member
        assert rows[9]["review_user_id"] == seed.member
        assert rows[10]["review_user_id"] == seed.owner
        kept = await db.fetchrow("SELECT * FROM board_cards WHERE project_id=$1", disabled)
        assert kept is not None and kept["stage"] == "planned"
        assert (
            await db.fetchval("SELECT board_enabled FROM projects WHERE id=$1", disabled) is False
        )
        moved = await db.fetchval("SELECT last_moved_at FROM projects WHERE id=$1", opened)
        assert moved >= newer
        assert moved < private_moved
        quiet_moved = await db.fetchval("SELECT last_moved_at FROM projects WHERE id=$1", quiet)
        created = await db.fetchval("SELECT created_at FROM projects WHERE id=$1", quiet)
        assert quiet_moved == created
        forced = await db.fetch(
            """SELECT relname, relforcerowsecurity FROM pg_class
               WHERE relname = ANY($1::text[])""",
            [
                "projects",
                "board_cards",
                "board_comments",
                "board_links",
                "files",
                "threads",
                "memberships",
                "audit_log",
                "board_events",
                "board_sources",
                "runs",
                "bots",
                "work_captures",
            ],
        )
        assert forced and all(row["relforcerowsecurity"] for row in forced)
        assert not await db.fetchval(
            "SELECT EXISTS(SELECT FROM board_cards WHERE needs_review AND review_user_id IS NULL)"
        )
