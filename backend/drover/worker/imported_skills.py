"""The three tools that reach an imported skill. Each needs a grant and passes the tool gate."""

import asyncio
import io
import json
import tarfile
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import cast
from uuid import UUID

from drover.agents.governance import JsonValue, ToolOutcome
from drover.data import TenantWork
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.sandboxes import GovernedSandbox, SandboxScript
from drover.skills.contents import SkillContents, read_files
from drover.skills.document import FILE_NAME, is_name, quoted
from drover.skills.service import LOAD_IMPORTED, READ_FILE, RUN_SCRIPT, missing_keys
from drover.worker.ledger import Claim

NAMES = frozenset({LOAD_IMPORTED, READ_FILE, RUN_SCRIPT})
MAX_TEXT_BYTES = 1 << 20
_MAX_ARGUMENTS = 50
_MAX_ARGUMENT_CHARACTERS = 4000

_NO_SKILL = "You have no imported skill with that name. Use a name from your list of skills."
_NO_FILE = "This skill has no such file. Use a path from the list skill_load_imported returns."
_NOT_TEXT = "That file is not text, so it cannot be read here."
_TOO_LONG = "That file is larger than 1 MB, the most that can be read here."
_MISSING = "The files of this skill are missing from this server's file store."
_ARGUMENTS = "Give the script's arguments as a list of at most 50 texts, 4,000 characters in all."
_SECONDS = "Give timeout_seconds as a whole number from 1 to 300."


@dataclass(frozen=True, slots=True)
class SkillCall:
    """One call that may go ahead: the skill as it is now, and what is asked of it."""

    tool: str
    name: str
    content_hash: str
    document: str = field(repr=False)
    files: Mapping[str, int]
    archive: UUID | None
    path: str = ""
    arguments: tuple[str, ...] = ()
    seconds: int = 60


async def find(
    work: TenantWork,
    claim: Claim,
    sandbox: GovernedSandbox | None,
    tool: str,
    asked: Mapping[str, object],
) -> SkillCall | str:
    """What the call asks for, or the sentence that says why there is no such thing. A skill that
    is not on for the bot, waits for a key, or was not imported is no imported skill it has."""
    name = asked.get("skill")
    name = name.strip().removeprefix("@") if isinstance(name, str) else ""
    row = (
        await work.connection.fetchrow(
            f"""SELECT s.document,s.content_hash,s.content_files::text files,s.content_file_id
                FROM skills s JOIN bot_skills e ON e.skill_id=s.id
                WHERE s.name=$1 AND e.bot_id=$2 AND s.source='import'
                  AND cardinality({missing_keys("e.bot_id")})=0""",  # noqa: S608 - fixed text.
            name,
            claim.bot,
        )
        if is_name(name)
        else None
    )
    if row is None:
        return _NO_SKILL
    files = {file["path"]: file["size"] for file in json.loads(row["files"])}
    found = SkillCall(
        tool, name, row["content_hash"], row["document"], files, row["content_file_id"]
    )
    if tool == LOAD_IMPORTED:
        return found
    path = asked.get("path")
    if not isinstance(path, str) or path not in files:
        return _NO_FILE
    if tool == READ_FILE:
        too_long = files[path] > MAX_TEXT_BYTES
        return _TOO_LONG if too_long else replace(found, path=path)
    if sandbox is None:
        return "This server has no sandbox, so no script can run."
    if (refusal := await sandbox.script_refusal(work, claim.run)) is not None:
        return refusal
    arguments = asked.get("arguments") or []
    if (
        not isinstance(arguments, list)
        or len(arguments) > _MAX_ARGUMENTS
        or not all(isinstance(one, str) and "\0" not in one for one in arguments)
        or sum(map(len, arguments)) > _MAX_ARGUMENT_CHARACTERS
    ):
        return _ARGUMENTS
    seconds = asked.get("timeout_seconds", found.seconds)
    if type(seconds) is not int or not 1 <= seconds <= 300:
        return _SECONDS
    return replace(found, path=path, arguments=tuple(arguments), seconds=seconds)


def loaded(call: SkillCall) -> ToolOutcome:
    """skill.load_imported: the SKILL.md as quoted reference text, and what lies beside it."""
    files = [{"path": path, "size": size} for path, size in call.files.items()]
    return ToolOutcome(
        cast("JsonValue", {"document": quoted(call.name, call.document), "files": files})
    )


async def read(call: SkillCall, space: UUID) -> ToolOutcome:
    """skill.read_file: one text file, quoted as the skill's own text is."""
    content = (await _contents(call, space, [call.path]))[call.path]
    try:
        text = content.decode()
    except UnicodeDecodeError:
        return refused(_NOT_TEXT)
    if "\0" in text:
        return refused(_NOT_TEXT)
    return ToolOutcome({"path": call.path, "content": quoted(call.name, text)})


async def script(call: SkillCall, space: UUID) -> SandboxScript:
    """The whole folder as the sandbox gets it, with the one script to run."""
    others = await _contents(call, space, list(call.files))
    packed = await asyncio.to_thread(_pack, {FILE_NAME: call.document.encode(), **others})
    return SandboxScript(
        f"{call.name}-{call.content_hash[:12]}", packed, call.path, call.arguments, call.seconds
    )


def refused(sentence: str) -> ToolOutcome:
    return ToolOutcome({"error": sentence}, True)


class SkillFilesMissing(Exception):
    """The stored folder could not be read."""

    def __init__(self) -> None:
        super().__init__(_MISSING)


async def _contents(call: SkillCall, space: UUID, wanted: list[str]) -> dict[str, bytes]:
    if call.archive is None:
        raise SkillFilesMissing
    try:
        contents = SkillContents(FileSettings.from_environment(), space)
        return await read_files(contents.path(call.archive), wanted)
    except (Problem, OSError, KeyError, zipfile.BadZipFile) as missing:
        raise SkillFilesMissing from missing


def _pack(files: Mapping[str, bytes]) -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as folder:
        for path, content in files.items():
            entry = tarfile.TarInfo(path)
            entry.size, entry.mode = len(content), 0o644
            folder.addfile(entry, io.BytesIO(content))
    return packed.getvalue()
