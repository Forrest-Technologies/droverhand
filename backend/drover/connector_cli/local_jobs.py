"""Do one local.* job on the person's own computer, checked on this side too."""

from __future__ import annotations

import asyncio
import os
import stat
from collections.abc import Mapping, Sequence
from typing import Final, cast

from drover.connector_cli.errors import ConnectorRefusedError
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.local_process import (
    POSIX_SHELL,
    OutputCallback,
    StartedCallback,
    platform_name,
    run_command,
)
from drover.connector_cli.models import (
    MAX_COMMAND_CHARACTERS,
    MAX_FILE_BYTES,
    MAX_LIST_ENTRIES,
    JobOutcome,
)
from drover.connector_cli.screens import (
    NO_SCREEN_SENTENCE,
    SCREEN_JOB_KINDS,
    ScreenCaller,
    ScreenHost,
)

TOO_LARGE_SENTENCE: Final = (
    "That file is larger than one mebibyte, so it cannot be read or written this way."
)
NO_AGENT_SENTENCE: Final = (
    "This computer has no agent. Its person can name one where the connector runs."
)
_MISSING_JOB_SENTENCE: Final = "The job came without what it needs."


class LocalJobs:
    def __init__(
        self,
        guard: FolderGuard,
        *,
        screen: ScreenHost | None = None,
        caller: ScreenCaller | None = None,
        started: StartedCallback | None = None,
        shell: Sequence[str] = POSIX_SHELL,
    ) -> None:
        self._guard = guard
        self._screen = screen
        self._caller = caller
        self._started = started
        self._shell = shell

    async def do(self, kind: str, request: object, output: OutputCallback) -> JobOutcome:
        try:
            if kind == "run":
                return await self._run(self._read_run(request), output)
            if kind == "read_file":
                return await self._read_file(self._read_path(request))
            if kind == "write_file":
                return await self._write_file(self._read_write(request))
            if kind == "list_files":
                return await self._list_files(self._read_path(request))
            if kind == "agent":
                return _error(NO_AGENT_SENTENCE)
            if kind in SCREEN_JOB_KINDS:
                if self._screen is None or self._caller is None:
                    return _error(NO_SCREEN_SENTENCE)
                return await self._screen.execute(kind, request, self._caller)
            return _error(
                f"This connector does not do {kind} jobs. Update the connector on this computer."
            )
        except ConnectorRefusedError as refusal:
            return _error(str(refusal))
        except OSError as failure:
            return _error(str(failure))

    async def _run(self, request: Mapping[str, object], output: OutputCallback) -> JobOutcome:
        command = request.get("command")
        if (
            not isinstance(command, str)
            or not command.strip()
            or len(command) > MAX_COMMAND_CHARACTERS
        ):
            return _error(f"A command is needed, at most {MAX_COMMAND_CHARACTERS} characters long.")
        folder_value = request.get("folder")
        if folder_value is not None and not isinstance(folder_value, str):
            raise ConnectorRefusedError(_MISSING_JOB_SENTENCE)
        timeout_value = request.get("timeoutSeconds")
        if not isinstance(timeout_value, int) or isinstance(timeout_value, bool):
            raise ConnectorRefusedError(_MISSING_JOB_SENTENCE)
        folder = self._guard.resolve_folder(folder_value)
        timeout = (
            None if timeout_value <= 0 or timeout_value == 2_147_483_647 else float(timeout_value)
        )
        result = await run_command(command, folder, timeout, output, self._started, self._shell)
        return _ok(
            {
                "exitCode": result.exit_code,
                "timedOut": result.timed_out,
                "platform": platform_name(),
            }
        )

    async def _read_file(self, path: str | None) -> JobOutcome:
        display = path or ""
        real = self._guard.resolve(display)
        try:
            info = await asyncio.to_thread(os.stat, real)
        except FileNotFoundError:
            return _error(f"There is no file at {display}.")
        if not stat.S_ISREG(info.st_mode):
            return _error(f"There is no file at {display}.")
        if info.st_size > MAX_FILE_BYTES:
            return _error(TOO_LARGE_SENTENCE)
        content_bytes = await asyncio.to_thread(_read_bounded, real, MAX_FILE_BYTES)
        if content_bytes is None:
            return _error(TOO_LARGE_SENTENCE)
        text = _text_of(content_bytes)
        return _ok(
            {
                "path": real,
                "content": text,
                "size": len(content_bytes),
                "binary": text is None,
            }
        )

    async def _write_file(self, request: Mapping[str, object]) -> JobOutcome:
        path_value = request.get("path")
        content = request.get("content")
        if not isinstance(path_value, str) or not isinstance(content, str):
            raise ConnectorRefusedError(_MISSING_JOB_SENTENCE)
        try:
            content_bytes = content.encode("utf-8")
        except UnicodeEncodeError as error:
            return _error(str(error))
        if len(content_bytes) > MAX_FILE_BYTES:
            return _error(TOO_LARGE_SENTENCE)
        real = self._guard.resolve(path_value, write=True)
        if await asyncio.to_thread(os.path.isdir, real):
            return _error(f"{path_value} is a folder.")
        await asyncio.to_thread(_write_bytes, real, content_bytes)
        return _ok({"path": real, "bytes": len(content_bytes)})

    async def _list_files(self, path: str | None) -> JobOutcome:
        if path is None or not path.strip():
            entries = [
                {"name": folder.path, "kind": "folder", "size": None}
                for folder in self._guard.folders
            ]
            return _ok({"path": None, "entries": entries, "truncated": False})
        real = self._guard.resolve(path)
        if not await asyncio.to_thread(os.path.isdir, real):
            return _error(f"There is no folder at {path}.")
        found = await asyncio.to_thread(_list_entries, real)
        return _ok({"path": real, "entries": found[0], "truncated": found[1]})

    def _read_path(self, request: object) -> str | None:
        values = _mapping(request)
        value = values.get("path")
        if value is not None and not isinstance(value, str):
            raise ConnectorRefusedError(_MISSING_JOB_SENTENCE)
        return value

    def _read_write(self, request: object) -> Mapping[str, object]:
        return _mapping(request)

    def _read_run(self, request: object) -> Mapping[str, object]:
        return _mapping(request)


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ConnectorRefusedError(_MISSING_JOB_SENTENCE)
    return cast("Mapping[str, object]", value)


def _ok(result: object) -> JobOutcome:
    return JobOutcome(result=result, is_error=False)


def _error(sentence: str) -> JobOutcome:
    return JobOutcome(result={"error": sentence}, is_error=True)


def _text_of(content: bytes) -> str | None:
    if b"\x00" in content:
        return None
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_bounded(path: str, limit: int) -> bytes | None:
    with open(path, "rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        return None
    return data


def _write_bytes(path: str, content: bytes) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(content)


def _list_entries(path: str) -> tuple[list[dict[str, object]], bool]:
    raw: list[dict[str, object]] = []
    try:
        with os.scandir(path) as iterator:
            for entry in iterator:
                if len(raw) > MAX_LIST_ENTRIES:
                    break
                try:
                    if entry.is_symlink() or entry.is_junction():
                        kind = "link"
                        size: int | None = None
                    elif entry.is_dir(follow_symlinks=False):
                        kind = "folder"
                        size = None
                    else:
                        kind = "file"
                        size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                raw.append({"name": entry.name, "kind": kind, "size": size})
    except OSError:
        # An entry that disappears or cannot be read is left out, as IgnoreInaccessible does.
        if not raw:
            raise
    truncated = len(raw) > MAX_LIST_ENTRIES
    raw = raw[:MAX_LIST_ENTRIES]
    raw.sort(key=lambda item: str(item["name"]))
    return raw, truncated
