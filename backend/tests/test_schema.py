import re
from pathlib import Path

import asyncpg
import pytest

from drover.schema import MIGRATION_IDS, migrate


def test_history_matches_reference() -> None:
    source = Path(__file__).resolve().parents[2] / "src/Drover.Data/Migrations"
    ids = sorted(
        name
        for path in source.glob("*.cs")
        for name in re.findall(r'Migration\("([^"]+)"', path.read_text(encoding="utf-8"))
    )
    assert len(ids) == 105
    assert tuple(ids) == MIGRATION_IDS


async def test_reapply_and_reject_unknown_history(database: asyncpg.Connection) -> None:
    with pytest.raises(PermissionError):
        await migrate(database)
    await database.execute("SET ROLE drover_owner")
    try:
        await migrate(database)
        assert await database.fetchval('SELECT count(*) FROM "__EFMigrationsHistory"') == 105
        await database.execute(
            """INSERT INTO "__EFMigrationsHistory" VALUES ('20990101000000_Future', 'test')"""
        )
        with pytest.raises(RuntimeError, match="Unknown"):
            await migrate(database)
    finally:
        await database.execute("RESET ROLE")
