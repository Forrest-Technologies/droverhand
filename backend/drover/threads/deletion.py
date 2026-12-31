"""Remove a private side conversation while preserving the space's usage ledger."""

import json
from uuid import UUID

from drover.files import FileSettings
from drover.files.storage import UnsafeStorageError
from drover.files.store import FileStore
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.runs.contracts import UserSignal
from drover.runs.signals import signal_users
from drover.threads.service import Threads


async def delete_side_chat(
    service: Threads,
    thread: UUID,
    settings: FileSettings,
    policy: Policy,
    *,
    only_if_empty: bool = False,
) -> None:
    space, user = service.space, service.user
    async with service.scope.begin() as work:
        db = work.connection
        row = await db.fetchrow("SELECT * FROM threads WHERE id=$1 FOR UPDATE", thread)
        if not row:
            raise Problem(404)
        if row["owner_user_id"] != user or row["audience_user_id"] != user:
            raise Problem(403)
        if row["is_main"] or row["origin"] == "delegation":
            raise Problem(409, "Only side chats can be deleted.")
        if only_if_empty and (
            row["bot_id"] != space
            or await db.fetchval(
                """SELECT EXISTS(SELECT FROM messages WHERE thread_id=$1)
                   OR EXISTS(SELECT FROM files WHERE thread_id=$1)""",
                thread,
            )
        ):
            raise Problem(409, "This chat is no longer empty.")
        tree = await db.fetch(
            """SELECT id,thread_id,status FROM runs WHERE root_run_id IN
            (SELECT root_run_id FROM runs WHERE thread_id=$1
             OR thread_id IN (SELECT id FROM threads WHERE reviews_thread_id=$1))""",
            thread,
        )
        if any(r["status"] in {"running", "queued", "waiting"} for r in tree):
            raise Problem(409, "Wait for the bot to finish, or stop it, then try again.")
        runs = [r["id"] for r in tree]
        threads = list({thread, *(r["thread_id"] for r in tree)})
        if len(threads) > 1:
            children = await db.fetch(
                """SELECT id FROM threads WHERE id=ANY($1::uuid[]) AND id<>$2
                AND (origin='delegation' OR reviews_thread_id=$2) ORDER BY id FOR UPDATE""",
                threads,
                thread,
            )
            if len(children) != len(threads) - 1:
                raise Problem(409, "The run tree contains another conversation.")
        if policy.enabled("AllowMemoryService"):
            await db.execute(
                """INSERT INTO memory_forget_requests(id,space_id,kind,person_id,bot_id,thread_id)
                               VALUES($1,$2,'conversation',$3,$4,$5)""",
                uuid7(),
                space,
                user,
                row["bot_id"],
                thread,
            )
        await db.execute(
            "UPDATE bot_schedules SET last_run_id=NULL WHERE last_run_id=ANY($1::uuid[])", runs
        )
        await db.execute(
            """UPDATE memories SET source_thread_id=NULL,source_message_id=NULL
            WHERE source_thread_id=ANY($1::uuid[])""",
            threads,
        )
        await db.execute("DELETE FROM agent_sessions WHERE thread_id=ANY($1::uuid[])", threads)
        await db.execute(
            """DELETE FROM tool_calls WHERE thread_id=ANY($1::uuid[])
             OR run_id=ANY($2::uuid[]) OR child_run_id=ANY($2::uuid[])""",
            threads,
            runs,
        )
        await db.execute(
            "DELETE FROM phone_calls WHERE thread_id=ANY($1::uuid[]) OR run_id=ANY($2::uuid[])",
            threads,
            runs,
        )
        await db.execute(
            """DELETE FROM run_events WHERE thread_id=ANY($1::uuid[]) OR
            run_id=ANY($2::uuid[]) OR root_run_id=ANY($2::uuid[])""",
            threads,
            runs,
        )
        files = await db.fetch(
            "DELETE FROM files WHERE thread_id=ANY($1::uuid[]) RETURNING id,size,storage_key",
            threads,
        )
        await db.execute(
            "UPDATE messages SET parent_id=NULL WHERE thread_id=ANY($1::uuid[]) AND parent_id IS NOT NULL",
            threads,
        )
        # A routine's report with a card stands in the main conversation, which stays.
        await db.execute(
            """UPDATE messages m SET run_id=NULL FROM runs r WHERE r.id=m.run_id
            AND r.id=ANY($2::uuid[]) AND r.trigger='schedule' AND m.thread_id<>ALL($1::uuid[])""",
            threads,
            runs,
        )
        await db.execute(
            "DELETE FROM messages WHERE thread_id=ANY($1::uuid[]) OR run_id=ANY($2::uuid[])",
            threads,
            runs,
        )
        await db.execute("DELETE FROM thread_reads WHERE thread_id=ANY($1::uuid[])", threads)
        await db.execute("DELETE FROM threads WHERE id=ANY($1::uuid[])", threads)
        if files:
            await db.execute(
                "UPDATE spaces SET stored_file_bytes=greatest(0,stored_file_bytes-$2) WHERE id=$1",
                space,
                sum(f["size"] for f in files),
            )
        await db.execute(
            """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
            VALUES($1,$2,'user',$3,'thread.deleted','thread',$4,$5)""",
            uuid7(),
            space,
            user,
            thread,
            json.dumps({"bot_id": str(row["bot_id"]), "files": len(files)}),
        )
        await signal_users(work, space, [user], UserSignal(kind="thread.changed", threadId=thread))
        await work.commit()
    store = FileStore(service.pool, settings)
    removed = []
    for file in files:
        try:
            await store.delete(space, file["storage_key"])
        except (OSError, UnsafeStorageError):
            # The deletion trigger has persisted a receipt for retry.
            continue
        removed.append(file["id"])
    if removed:
        async with service.scope.begin() as work:
            await work.connection.execute(
                "DELETE FROM pending_upload_deletions WHERE id=ANY($1::uuid[])", removed
            )
            await work.commit()
