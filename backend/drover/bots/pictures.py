"""Bound image decoding and release only unreferenced bot files."""

import asyncio
import sys
from pathlib import Path
from uuid import UUID

from drover.files.service import Files

_slots = asyncio.Semaphore(2)


async def clean_picture(raw: bytes, limit: int) -> bytes | None:
    if not raw or len(raw) > limit:
        return None
    async with _slots:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(Path(__file__).with_name("decode.py").resolve()),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={},
            cwd="/",
        )
        try:
            async with asyncio.timeout(8):
                result, _ = await process.communicate(raw)
        except TimeoutError:
            return None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        return result if process.returncode == 0 and 0 < len(result) <= limit else None


async def remove(
    files: Files, bot: UUID, *, file: UUID | None = None, sheet: bool = False, job: bool = False
) -> bool:
    async with files.scope.begin() as work:
        db = work.connection
        row = await db.fetchrow(
            """SELECT avatar->>'file_id' AS picture,avatar->>'sheet_file_id' AS sheet
            FROM bots WHERE id=$1 FOR UPDATE""",
            bot,
        )
        if row is None:
            return False
        ids: set[UUID] = set()
        if job:
            removed = await db.fetchrow(
                """DELETE FROM look_jobs WHERE bot_id=$1
                RETURNING sheet_file_id,still_file_id,CASE WHEN owns_source THEN source_file_id END AS source""",
                bot,
            )
            if removed is None:
                return False
            ids.update(value for value in removed.values() if value)
        elif file:
            ids.add(file)
        else:
            current = row["sheet" if sheet else "picture"]
            if current:
                ids.add(UUID(current))
                await db.execute(
                    """UPDATE bots SET avatar=avatar-$2::text[] WHERE id=$1""",
                    bot,
                    ["sheet", "sheet_file_id"] if sheet else ["file_id"],
                )
        keys: list[str] = []
        for candidate in sorted(ids):
            owned = await db.fetchrow(
                """SELECT size,storage_key FROM files WHERE id=$1 AND bot_id IS NOT NULL
                AND ($2::uuid IS NULL OR bot_id=$2) FOR UPDATE""",
                candidate,
                bot if job or file else None,
            )
            if not owned or await db.fetchval(
                """SELECT EXISTS(SELECT FROM bots
                WHERE avatar->>'file_id'=$1 OR avatar->>'sheet_file_id'=$1)""",
                str(candidate),
            ):
                if file:
                    return False
                continue
            await db.execute("DELETE FROM files WHERE id=$1", candidate)
            await db.execute(
                "UPDATE spaces SET stored_file_bytes=stored_file_bytes-$2 WHERE id=$1",
                files.space,
                owned["size"],
            )
            keys.append(owned["storage_key"])
        await work.commit()
    for key in keys:
        await asyncio.to_thread(files.store.delete, files.space, key)
    return True
