"""Stage sandbox output privately and attach it only after after-tool governance."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import cast
from uuid import UUID

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.data import DatabasePool, TenantWork
from drover.files.series import join_bot_share
from drover.files.service import Files, StoredFile
from drover.files.settings import FileSettings
from drover.policy import Policy
from drover.sandboxes.execution import SandboxInvocationResult
from drover.worker.ledger import Claim
from drover.worker.publication import PendingFile


async def stage(
    pool: DatabasePool,
    policy: Policy,
    claim: Claim,
    call: UUID,
    source: UUID,
    answer: SandboxInvocationResult,
) -> PendingFile | ToolOutcome:
    """Keep bytes pending until caller's after-tool rule transaction accepts them."""
    if answer.is_error:
        return _outcome(answer)
    if (answer.file is None) == (answer.picture is None):
        return _error("The sandbox did not return one publishable file.")
    settings = _settings(policy)
    allowed = await _can_stage(pool, claim, call, source, settings)
    if not allowed:
        return _error("This sandbox file is no longer authorized.")
    if answer.file is not None:
        content = answer.file.content
        name = answer.file.name
        caption = answer.file.caption
        expect_image = False
    else:
        picture = answer.picture
        if picture is None:
            return _error("The sandbox did not return a picture.")
        content = picture.png
        name = f"sandbox-screen-{call.hex}.png"
        caption = None
        expect_image = True
    if not content or len(content) > settings.max_file_bytes:
        return _error("The sandbox file exceeds the file limit.")
    files = Files(pool, settings, claim.space, claim.user)

    async def chunks() -> AsyncIterator[bytes]:
        yield content

    uploaded = await files.upload_sandbox(
        claim.thread,
        claim.bot,
        name,
        chunks(),
        len(content),
        expect_image=expect_image,
    )
    if uploaded.file is None:
        return _error(_file_problem(uploaded.problem))
    stored = uploaded.file
    discarded: list[str] = []

    async def attach(work: TenantWork) -> bool | dict[str, object]:
        return await _attach(work, claim, call, source, stored, caption, settings, discarded)

    async def cleanup() -> None:
        await files.remove_generated_pending(stored.id, claim.bot)
        for key in discarded:
            await files.discard_stored(key)

    value = dict(answer.result)
    value.update(
        {
            "file_id": str(stored.id),
            "name": stored.name,
            "media_type": stored.content_type,
            "size": stored.size,
        }
    )
    return PendingFile(ToolOutcome(cast("JsonValue", value)), attach, cleanup)


async def _can_stage(
    pool: DatabasePool,
    claim: Claim,
    call: UUID,
    source: UUID,
    settings: FileSettings,
) -> bool:
    async with claim.begin(pool) as work:
        await claim.lock(work)
        row = await work.connection.fetchrow(
            """SELECT m.parts::text parts FROM tool_calls c
               JOIN messages m ON m.id=$3 AND m.thread_id=c.thread_id AND m.run_id=c.run_id
               JOIN tools t ON t.id=c.tool_id AND t.space_id=c.space_id
               WHERE c.id=$1 AND c.run_id=$2 AND c.status='running'
                 AND c.tool_definition_hash=t.definition_hash
                 AND t.name IN ('sandbox.share_file','computer.screenshot')
                 AND c.tool_name IN (t.name,replace(t.name,'.','_')) AND t.state='available'
                 AND EXISTS(SELECT 1 FROM effective_grants($4) g
                            WHERE g.tool_id=c.tool_id AND g.effect IN ('ask','allow'))
                 AND NOT EXISTS(SELECT 1 FROM tool_grants review
                   JOIN bot_ancestors a ON a.ancestor_bot_id=review.bot_id
                   WHERE a.descendant_bot_id=$4 AND review.tool_id=c.tool_id
                     AND review.review_state<>'current')
               FOR UPDATE OF c,m,t""",
            call,
            claim.run,
            source,
            claim.bot,
        )
        if row is None or not _has_call(row["parts"], call):
            return False
        return _file_count(row["parts"]) < settings.max_files_per_message


async def _attach(
    work: TenantWork,
    claim: Claim,
    call: UUID,
    source: UUID,
    file: StoredFile,
    caption: str | None,
    settings: FileSettings,
    discarded: list[str],
) -> bool | dict[str, object]:
    run = await claim.lock(work)
    if run["cancel_requested_at"]:
        return False
    row = await work.connection.fetchrow(
        """SELECT m.parts::text parts FROM tool_calls c
           JOIN messages m ON m.id=$3 AND m.thread_id=c.thread_id AND m.run_id=c.run_id
           JOIN tools t ON t.id=c.tool_id AND t.space_id=c.space_id
           WHERE c.id=$1 AND c.run_id=$2 AND c.status='running'
             AND c.tool_definition_hash=t.definition_hash
             AND c.tool_name IN (t.name,replace(t.name,'.','_'))
             AND t.name IN ('sandbox.share_file','computer.screenshot')
           FOR UPDATE OF c,m,t""",
        call,
        claim.run,
        source,
    )
    if (
        row is None
        or not _has_call(row["parts"], call)
        or _file_count(row["parts"]) >= settings.max_files_per_message
    ):
        return False
    joined = await join_bot_share(
        work.connection,
        pending_id=file.id,
        thread_id=claim.thread,
        bot_id=claim.bot,
        message_id=source,
        caption=caption,
    )
    if joined is None:
        return False
    kept = joined.file
    if joined.discarded_key:
        discarded.append(joined.discarded_key)
    part: dict[str, object] = {
        "type": "image" if kept.content_type.startswith("image/") else "file",
        "name": kept.name,
        "file_id": str(kept.id),
        "media_type": kept.content_type,
        "size": kept.size,
        "caption": caption,
        "width": kept.width,
        "height": kept.height,
        "alt_text": None,
        "tool_call_id": str(call),
    }
    await work.connection.execute(
        "UPDATE messages SET parts=parts||$2::jsonb WHERE id=$1",
        source,
        json.dumps([part]),
    )
    await work.connection.execute(
        "UPDATE tool_calls SET result_file_id=$2 WHERE id=$1", call, kept.id
    )
    if joined.unchanged:
        return {
            "file_id": str(kept.id),
            "name": kept.name,
            "media_type": kept.content_type,
            "size": kept.size,
            "unchanged": True,
        }
    return True


def _settings(policy: Policy) -> FileSettings:
    settings = FileSettings.from_environment(sandbox_available=True)

    def maximum(name: str, current: int) -> int:
        raw = policy.values[name]
        return current if raw == "No limit" else min(current, int(raw))

    return replace(
        settings,
        max_file_bytes=maximum(
            "MaxSandboxFileBytes", maximum("MaxFileBytes", settings.max_file_bytes)
        ),
        max_space_bytes=min(
            settings.max_space_bytes,
            policy.limit("MaxSpaceFileMegabytes") * 1024 * 1024,
        ),
        max_files_per_message=maximum("MaxFilesPerMessage", settings.max_files_per_message),
    )


def _has_call(parts: str, call: UUID) -> bool:
    return any(
        item.get("type") == "tool_call" and item.get("tool_call_id") == str(call)
        for item in json.loads(parts)
        if isinstance(item, dict)
    )


def _file_count(parts: str) -> int:
    return sum(
        1
        for item in json.loads(parts)
        if isinstance(item, dict) and item.get("type") in {"image", "file"}
    )


def _outcome(answer: SandboxInvocationResult) -> ToolOutcome:
    return ToolOutcome(cast("JsonValue", answer.result), answer.is_error)


def _error(message: str) -> ToolOutcome:
    return ToolOutcome({"error": message}, True)


def _file_problem(problem: str | None) -> str:
    return {
        "too_large": "The sandbox file exceeds the file limit.",
        "space_full": "This space has no room for another file.",
        "private_conversation": "This conversation cannot share files from the sandbox.",
    }.get(problem or "", "The sandbox file could not be kept.")
