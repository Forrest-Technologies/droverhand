"""Apply the historical SQL exported from Drover.Data without a CLR dependency."""

import re
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from drover.config import Database

_ROOT = Path(__file__).parent
_LOCK = 0x44524F5645520001
_END = re.compile(
    r"""INSERT INTO "__EFMigrationsHistory" \(migration_id, product_version\)
VALUES \('(\d{14}_\w+)', '[\d.]+'\);"""
)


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
        elif match[1] == "20261119201057_ConversationSearchRecentMessages":
            # This specific migration rebuilds an index CONCURRENTLY, outside a transaction.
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


_INTRO, _STEPS = _load()
MIGRATION_IDS = tuple(step.name for step in _STEPS)


async def configure_database(admin: asyncpg.Connection) -> None:
    """Configure database-local privileges after the cluster roles are provisioned."""
    async with admin.transaction():
        await admin.execute("SELECT pg_advisory_xact_lock($1)", _LOCK)
        await admin.execute((_ROOT / "database.sql").read_text(encoding="utf-8"))


async def migrate(owner: asyncpg.Connection) -> None:
    """Run only on a dedicated owner connection with no active transaction."""
    if owner.is_in_transaction() or await owner.fetchval("SELECT current_user") != "drover_owner":
        raise PermissionError("A dedicated migration owner connection is required")
    await owner.execute("SELECT pg_advisory_lock($1)", _LOCK)
    try:
        await owner.execute(_INTRO)
        rows = await owner.fetch(
            'SELECT migration_id FROM "__EFMigrationsHistory" ORDER BY migration_id COLLATE "C"'
        )
        applied = tuple(row["migration_id"] for row in rows)
        if applied != MIGRATION_IDS[: len(applied)]:
            raise RuntimeError("Unknown or non-contiguous migration history")
        for step in _STEPS[len(applied) :]:
            if step.transactional:
                async with owner.transaction():
                    await owner.execute(step.statements[0])
            else:
                for sql in step.statements:
                    await owner.execute(sql)
    finally:
        await owner.execute("SELECT pg_advisory_unlock($1)", _LOCK)


async def initialize(admin_config: Database, owner_config: Database, app_config: Database) -> None:
    """Operator-only bootstrap. Provision cluster roles and migrate as their schema owner."""
    admin = await asyncpg.connect(admin_config.dsn(), timeout=admin_config.timeout)
    try:
        async with admin.transaction():
            await admin.execute("SELECT pg_advisory_xact_lock($1)", _LOCK)
            await admin.execute((_ROOT / "roles.sql").read_text(encoding="utf-8"))
            for config in (owner_config, app_config):
                statement = await admin.fetchval(
                    "SELECT format('ALTER ROLE %I PASSWORD %L', $1::text, $2::text)",
                    config.role,
                    config.password,
                )
                await admin.execute(statement)
            await admin.execute((_ROOT / "database.sql").read_text(encoding="utf-8"))
    finally:
        await admin.close()
    owner = await asyncpg.connect(owner_config.dsn(), timeout=owner_config.timeout)
    try:
        await migrate(owner)
    finally:
        await owner.close()
