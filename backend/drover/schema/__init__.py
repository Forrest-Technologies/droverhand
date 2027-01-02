"""Apply the historical SQL exported from Drover.Data without a CLR dependency."""

import asyncio
import enum
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from drover.config import Database
from drover.data.migrations import compatible_history
from drover.schema import memory_database
from drover.upgrade.state import MARKER_SQL, REFUSAL, UpgradeRequired, classify, record, unconverted

_ROOT = Path(__file__).parent
_LOCK = 0x44524F5645520001
_LOCK_POLL_SECONDS = 0.2
_END = re.compile(
    r"""INSERT INTO "__EFMigrationsHistory" \(migration_id, product_version\)
VALUES \('(\d{14}_\w+)', '[\d.]+'\);"""
)


# Drover.Data migrations that build an index CONCURRENTLY: drop if exists, create, record.
# Rerunning one that was interrupted drops the invalid index a failed concurrent build leaves and
# builds it again.
_CONCURRENT = frozenset({"20261119201057_ConversationSearchRecentMessages"})

# The migrations the Python server adds after the Drover.Data history ends, in order, each with
# whether it runs in one transaction. They are recorded in sys.python_migrations and never in
# __EFMigrationsHistory, so the other server reads exactly the history it knows and its readiness
# check stays at UpToDate. Each is additive and every statement can run again: a later Drover.Data
# migration may make the same objects, and the database it leaves upgrades cleanly.
_PYTHON = (
    ("20261219120000_RunsByThread", False),
    ("20261219140000_SandboxPointerHolds", True),
    ("20261219160000_MessagesNewestByThread", False),
    ("20261220100000_UserSessionRefreshGeneration", True),
    ("20261220103000_ConnectorRefreshRotation", True),
    ("20261220110000_SharedRateLimits", True),
    ("20261220120000_BrowserConnectorJobs", True),
    ("20261221100000_MessageSendKeys", True),
    ("20261221120000_SandboxScreenControls", True),
    ("20261221130000_SandboxScreenViewer", True),
    ("20261222100000_Skills", True),
    ("20261223100000_SandboxOwner", True),
    ("20261223100000_SummaryWanted", True),
    ("20261223110000_SearchEntries", True),
    ("20261223120000_SearchEntryIds", True),
    ("20261223130000_RecentSearches", True),
    ("20261223140000_SharedMemories", True),
    ("20261223145000_MemoryServiceStatus", True),
    ("20261223146000_RunContext", True),
    ("20261223150000_MemoryVectors", True),
    ("20261223160000_SkillSources", True),
    ("20261223170000_SkillProposals", True),
    ("20261223180000_Dreams", True),
    ("20261223190000_Knowledge", True),
    ("20261223120000_NotificationPreviews", True),
    ("20261224100000_BrowserPushFocus", True),
    ("20261225100000_ToolCatalogEntry", True),
    ("20261225120000_OpenApiTools", True),
    ("20261225130000_FileSeries", True),
    ("20261225130000_PersonInitiative", True),
    ("20261225140000_FirstMorning", True),
    ("20261225140000_Pages", True),
    ("20261225150000_AskBotToLookUp", True),
    ("20261225150000_YourChats", True),
    ("20261225160000_ChatNotes", True),
    ("20261225160000_MemoryModels", True),
    ("20261225170000_Awareness", True),
    ("20261225170000_ChatTitles", True),
    ("20261225180000_NoticedEvents", True),
    ("20261225190000_WatchedSources", True),
    ("20261225200000_FollowUps", True),
    ("20261225210000_LookAgain", True),
    ("20261226100000_ScreenTaint", True),
    ("20261226110000_MemoryThinking", True),
    ("20261226110000_ChatsFollowDefault", True),
    ("20261227100000_PlanDueDates", True),
    ("20261226115000_BoardMemberIndex", False),
    ("20261226120000_ProjectBoards", True),
    ("20261226130000_BoardWork", True),
    ("20261226131000_BoardRunIndexes", False),
    ("20261226132000_BoardWorkGuards", True),
    ("20261226140000_BoardRepositories", True),
    ("20261226150000_BoardReviews", True),
    ("20261226151000_BoardReviewGuards", True),
    ("20261226160000_ManagedBoardInstallations", True),
    ("20261231100000_BotPins", True),
    ("20261231110000_SharedSpaceOwner", True),
    ("20261231180000_FileDestinations", True),
    ("20261231190000_UsagePrices", True),
    ("20261231200000_ProviderLimits", True),
    ("20261231201500_BrowserPushThreadFocus", True),
    ("20270102120000_ProjectWorkLayer", True),
)
PYTHON_MIGRATIONS = tuple(name for name, _ in _PYTHON)

# The Python server's history. Readiness reads the ids as the application role, as it reads the
# other history through sys.applied_migration(); the rows hold no tenant data.
_PYTHON_HISTORY = """
CREATE TABLE IF NOT EXISTS sys.python_migrations (
    migration_id character varying(150) NOT NULL,
    applied_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_python_migrations PRIMARY KEY (migration_id)
);
REVOKE ALL ON sys.python_migrations FROM PUBLIC;
GRANT SELECT (migration_id) ON sys.python_migrations TO drover_app;
"""
# An earlier Python build wrote its own ids into __EFMigrationsHistory: they move to its table.
_MOVE_PYTHON_ROWS = """
WITH moved AS (
    DELETE FROM "__EFMigrationsHistory" WHERE migration_id = ANY($1::text[])
    RETURNING migration_id
)
INSERT INTO sys.python_migrations (migration_id) SELECT migration_id FROM moved
ON CONFLICT (migration_id) DO NOTHING
"""


@dataclass(frozen=True, slots=True)
class Migration:
    name: str
    statements: tuple[str, ...]
    transactional: bool


def _load() -> tuple[str, tuple[Migration, ...]]:
    text = (_ROOT / "history.sql").read_text(encoding="utf-8")
    intro, _, body = text.partition("START TRANSACTION;")
    body = "START TRANSACTION;" + body
    steps = []
    statements: tuple[str, ...]
    start = 0
    for match in _END.finditer(body):
        sql = body[start : match.end()].strip()
        start = match.end()
        if sql.startswith("START TRANSACTION;"):
            end = re.match(r"\s*COMMIT;", body[start:])
            if not end:
                raise ValueError("Missing migration transaction boundary")
            start += end.end()
            statements = (sql.removeprefix("START TRANSACTION;"),)
            atomic = True
        elif match[1] in _CONCURRENT:
            # These migrations rebuild an index CONCURRENTLY, outside a transaction.
            statements = tuple(sql.split(";\n\n", 2))
            if len(statements) != 3:
                raise ValueError("Unexpected concurrent index migration")
            atomic = False
        else:
            raise ValueError("Unexpected nontransactional migration")
        steps.append(Migration(match[1], statements, atomic))
    if not steps or body[start:].strip():
        raise ValueError("Incomplete migration history")
    return intro, tuple(steps)


def _python_steps() -> tuple[Migration, ...]:
    steps = []
    for name, atomic in _PYTHON:
        sql = (_ROOT / "python" / f"{name}.sql").read_text(encoding="utf-8").strip()
        # A concurrent build cannot run in a transaction or share a call with another statement.
        statements = (sql,) if atomic else tuple(part for part in sql.split(";\n\n") if part)
        steps.append(Migration(name, statements, atomic))
    return tuple(steps)


_INTRO, _STEPS = _load()
_PYTHON_STEPS = _python_steps()
# The Drover.Data history only: what __EFMigrationsHistory holds when it is up to date.
MIGRATION_IDS = tuple(step.name for step in _STEPS)


@asynccontextmanager
async def holding_lock(connection: asyncpg.Connection) -> AsyncIterator[None]:
    """Holds the migrations' advisory lock, waited for between statements and outside any
    transaction.

    A migration that builds an index CONCURRENTLY waits for every session whose snapshot is older
    than its own. A session blocked inside pg_advisory_lock, or waiting inside an open
    transaction, holds such a snapshot while it waits for that migration's lock, so the two
    deadlock: this is what several processes starting together did. Between statements and
    outside a transaction a session holds none, so the build does not wait for it.
    """
    while True:
        if await connection.fetchval("SELECT pg_try_advisory_lock($1)", _LOCK):
            break
        await asyncio.sleep(_LOCK_POLL_SECONDS)
    try:
        yield
    finally:
        await connection.execute("SELECT pg_advisory_unlock($1)", _LOCK)


async def configure_database(admin: asyncpg.Connection) -> None:
    """Configure database-local privileges after the cluster roles are provisioned."""
    async with holding_lock(admin), admin.transaction():
        await admin.execute((_ROOT / "database.sql").read_text(encoding="utf-8"))


async def migrate(owner: asyncpg.Connection) -> None:
    """Run only on a dedicated owner connection with no active transaction."""
    if owner.is_in_transaction() or await owner.fetchval("SELECT current_user") != "drover_owner":
        raise PermissionError("A dedicated migration owner connection is required")
    async with holding_lock(owner):
        # Read before anything below makes the tables it looks at. .NET data is changed only
        # after it is backed up and converted (drover.upgrade), so a migration never runs on it
        # first: the backup is of the data as the .NET server left it.
        if await unconverted(owner):
            raise UpgradeRequired(REFUSAL)
        initial = await classify(owner)
        await owner.execute(_INTRO)
        async with owner.transaction():
            await owner.execute(_PYTHON_HISTORY)
            await owner.execute(_MOVE_PYTHON_ROWS, list(PYTHON_MIGRATIONS))
            await owner.execute(MARKER_SQL)
            if initial is not None:
                await record(owner, initial)
        rows = await owner.fetch(
            'SELECT migration_id FROM "__EFMigrationsHistory" ORDER BY migration_id COLLATE "C"'
        )
        applied = tuple(row["migration_id"] for row in rows)
        if applied != MIGRATION_IDS[: len(applied)]:
            raise RuntimeError("Unknown or non-contiguous migration history")
        for step in _STEPS[len(applied) :]:
            await _run(owner, step)
        done = {
            row["migration_id"]
            for row in await owner.fetch("SELECT migration_id FROM sys.python_migrations")
        }
        if not compatible_history(frozenset(done), PYTHON_MIGRATIONS):
            raise RuntimeError("Unknown Python migration history")
        for step in _PYTHON_STEPS:
            if step.name not in done:
                await _run(owner, step)


async def _run(owner: asyncpg.Connection, step: Migration) -> None:
    if step.transactional:
        async with owner.transaction():
            await owner.execute(step.statements[0])
    else:
        for sql in step.statements:
            await owner.execute(sql)


async def initialize(admin_config: Database, owner_config: Database, app_config: Database) -> None:
    """Operator-only bootstrap. Provision cluster roles and migrate as their schema owner."""
    admin = await asyncpg.connect(admin_config.dsn(), timeout=admin_config.timeout)
    try:
        async with holding_lock(admin), admin.transaction():
            # roles.sql lets drover_app sign in, which the upgrade's backup has just stopped.
            if await unconverted(admin):
                raise UpgradeRequired(REFUSAL)
            await admin.execute((_ROOT / "roles.sql").read_text(encoding="utf-8"))
            for config in (owner_config, app_config):
                statement = await admin.fetchval(
                    "SELECT format('ALTER ROLE %I PASSWORD %L', $1::text, $2::text)",
                    config.role,
                    config.password,
                )
                await admin.execute(statement)
            await admin.execute((_ROOT / "database.sql").read_text(encoding="utf-8"))
        # Outside a transaction, which cannot create a database, and one process at a time.
        async with holding_lock(admin):
            await memory_database.provide(admin_config)
    finally:
        await admin.close()
    await _upgrade(owner_config)


async def _upgrade(owner_config: Database) -> None:
    owner = await asyncpg.connect(owner_config.dsn(), timeout=owner_config.timeout)
    try:
        await migrate(owner)
    finally:
        await owner.close()


class StartupMigration(enum.Enum):
    """What the serving process does about the database's migrations before it serves."""

    # Nothing: the one-off --initialize-database step is how migrations are applied.
    OFF = "off"
    # Apply pending migrations as drover_owner only. The roles already exist from an earlier
    # initialization, so the superuser password need not be kept on the serving process.
    OWNER_ONLY = "owner only"
    # The whole initialization, as the one-off step does it: roles, passwords, then migrations.
    FULL = "full"


def startup_migration(env: Mapping[str, str], *, allowed: bool) -> StartupMigration:
    """Lets an upgrade work without a separate step, where the deployment allows it.

    ``allowed`` is the AllowMigrationCredentialInServer rule. Only a connection built from
    Database__* settings qualifies: an explicit ConnectionStrings__Drover is a custom deployment,
    which initializes its database separately.
    """
    settings = {key.lower(): value for key, value in env.items()}

    def given(setting: str) -> bool:
        return any((settings.get(setting + suffix) or "").strip() for suffix in ("", "file"))

    if (
        not allowed
        or "connectionstrings__drover" in settings
        or not given("database__ownerpassword")
    ):
        return StartupMigration.OFF
    return StartupMigration.FULL if given("database__password") else StartupMigration.OWNER_ONLY


async def migrate_at_start(mode: StartupMigration) -> None:
    """Apply pending migrations before the first request.

    Safe to repeat and to run from several processes at once: both steps take the advisory lock
    (take_lock).
    The passwords are read for the one connection and not kept; the server then serves as
    drover_app as ever.
    """
    if mode is StartupMigration.FULL:
        await initialize(Database.load("postgres"), Database.load("drover_owner"), Database.load())
    elif mode is StartupMigration.OWNER_ONLY:
        await _upgrade(Database.load("drover_owner"))
    else:
        raise ValueError("There is nothing to apply at start")
