"""Fail-closed worker execution for dynamically registered sandbox tools."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import cast
from uuid import UUID

from drover.catalog import Builtin
from drover.data import TenantWork
from drover.git.command import GrantedAccount, scrub
from drover.sandboxes.broker import SandboxBroker
from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.limits import sandbox_file_bytes
from drover.sandboxes.protocol import Command, Picture
from drover.sandboxes.runtime import (
    HeldForBot,
    RawSandboxResult,
    SandboxBusy,
    SandboxRefusal,
    SandboxRuntime,
)
from drover.sandboxes.tools import COMPUTER_NAMES, sandbox_tools

_MAX_ARGUMENT_BYTES = 64 * 1024
_FALLBACK_FILE_BYTES = 1024 * 1024
_MAX_PATH_BYTES = 4096
_MAX_LIST_ENTRIES = 1000
_NEW_SANDBOX = (
    "This is a new sandbox: the one this bot used before was replaced, and its files with it."
)
_READ = """set -eu
path=$1
[ -f "$path" ] || { printf 'not a regular file' >&2; exit 66; }
size=$(wc -c < "$path")
[ "$size" -le "$2" ] || { printf 'file is too large' >&2; exit 75; }
cat -- "$path"
"""
_WRITE = """set -eu
path=$1
parent=$(dirname -- "$path")
mkdir -p -- "$parent"
cat > "$path"
"""
_LIST = """set -eu
path=$1
[ -d "$path" ] || { printf 'not a directory' >&2; exit 66; }
find -- "$path" -mindepth 1 -maxdepth 1 -printf '%f\\0%y\\0%s\\0' | head -z -n 3003
"""


class SandboxAuthorizationError(RuntimeError):
    """The current worker call may no longer use its sandbox authority."""


@dataclass(frozen=True, slots=True)
class SandboxRunContext:
    run_id: UUID
    bot_id: UUID
    thread_id: UUID
    space_id: UUID
    user_id: UUID
    lease_owner: str
    attempt: int


@dataclass(frozen=True, slots=True)
class SandboxCallStamp:
    tool_call_id: UUID
    tool_id: UUID
    tool_name: str
    definition_hash: str
    arguments: dict[str, object] = field(repr=False)
    approved: bool = False


@dataclass(frozen=True, slots=True)
class PreparedSandboxInvocation:
    tool_call_id: UUID
    tool: Builtin
    context: SandboxRunContext
    arguments: dict[str, object] = field(repr=False)
    taints_reads: bool = False
    git: tuple[GrantedAccount, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class SandboxSharedFile:
    path: str
    name: str
    content: bytes = field(repr=False)
    caption: str | None = None


@dataclass(frozen=True, slots=True)
class SandboxInvocationResult:
    result: dict[str, object]
    is_error: bool = False
    taints_run: bool = False
    picture: Picture | None = field(default=None, repr=False)
    file: SandboxSharedFile | None = field(default=None, repr=False)


class GovernedSandbox:
    """Check durable authority in-transaction, then perform provider I/O later."""

    def __init__(self, broker: SandboxBroker) -> None:
        self._broker = broker

    async def prepare(
        self,
        work: TenantWork,
        context: SandboxRunContext,
        stamp: SandboxCallStamp,
    ) -> PreparedSandboxInvocation:
        tools = {
            tool.name: tool for tool in sandbox_tools(self._broker.provider, self._broker.policy)
        }
        tool = tools.get(stamp.tool_name)
        if tool is None or tool.definitionHash != stamp.definition_hash:
            raise SandboxAuthorizationError("This sandbox call is no longer authorized.")
        max_file_bytes = sandbox_file_bytes(self._broker.policy)
        encoded = _encoded_arguments(
            stamp.arguments,
            maximum=(
                _MAX_ARGUMENT_BYTES + max_file_bytes
                if stamp.tool_name == "sandbox.write_file"
                else _MAX_ARGUMENT_BYTES
            ),
        )
        arguments = cast(dict[str, object], json.loads(encoded))
        row = await work.connection.fetchrow(
            """SELECT t.name,t.definition_hash,t.sensitivity,t.state,t.reviewed_definition,
                      g.effect,r.tainted,r.requires_call_approval,tc.status AS call_status,
                      tc.approval_request_id,tc.decided_at,tc.cleared_at,
                      b.sandbox_policy,b.sandbox_settings,
                      (h.audience_user_id='00000000-0000-0000-0000-000000000000'::uuid
                       OR (s.kind='personal' AND
                         (SELECT count(*)=1 FROM memberships one WHERE one.space_id=s.id)))
                        AS audience_covers,
                      NOT EXISTS (
                        SELECT 1 FROM tool_grants review
                        JOIN bot_ancestors ancestor ON ancestor.ancestor_bot_id=review.bot_id
                         AND ancestor.space_id=review.space_id
                        WHERE ancestor.descendant_bot_id=$2 AND review.tool_id=t.id
                          AND review.review_state<>'current') AS reviewed,
                      -- The git accounts a command's bot was given, read here so a command
                      -- costs no second round trip. A token private to another person is not
                      -- selected: it is theirs, and the vault would not open it here anyway.
                      CASE WHEN $6='sandbox.run' THEN (
                        SELECT jsonb_agg(jsonb_build_object(
                                 'id',a.id,'host',a.host,'external_id',a.external_id,
                                 'login',a.login,'access',g.access,'repositories',g.repositories,
                                 'uses_token',a.token_secret_id IS NOT NULL,'secret',k.id,
                                 'audience',k.audience_user_id,
                                 'sealed',encode(k.ciphertext,'base64'))
                               ORDER BY a.host,a.login)
                          FROM git_access g
                          JOIN git_accounts a ON a.space_id=g.space_id AND a.id=g.git_account_id
                          LEFT JOIN secrets k ON k.space_id=a.space_id AND k.id=a.token_secret_id
                           AND k.kind='git_token'
                           AND (NOT a.token_is_personal OR a.connected_by_user_id=$10)
                           AND k.audience_user_id=CASE WHEN a.token_is_personal THEN $10
                             ELSE '00000000-0000-0000-0000-000000000000'::uuid END
                         WHERE g.bot_id=$2 AND g.space_id=$9) END AS git
                 FROM tool_calls tc
                 JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
                 JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
                  AND root.cancel_requested_at IS NULL AND root.status='running'
                  AND root.lease_owner=$11 AND root.attempt=$12
                  AND root.lease_expires_at>clock_timestamp()
                 JOIN threads h ON h.id=r.thread_id AND h.bot_id=r.bot_id
                 JOIN bots b ON b.id=r.bot_id AND b.space_id=r.space_id AND b.status='active'
                 JOIN memberships m ON m.space_id=r.space_id AND m.user_id=r.principal_user_id
                 JOIN spaces s ON s.id=r.space_id
                 JOIN tools t ON t.id=tc.tool_id AND t.space_id=tc.space_id
                 JOIN effective_grants($2) g ON g.tool_id=t.id
                WHERE tc.id=$1 AND tc.run_id=$3 AND tc.thread_id=$4
                  AND tc.tool_id=$5 AND tc.tool_name=$6 AND tc.tool_definition_hash=$7
                  AND tc.arguments=$8::jsonb AND tc.audience_user_id=h.audience_user_id
                  AND t.source_kind='builtin' AND r.bot_id=$2 AND r.space_id=$9
                  AND r.principal_user_id=$10 AND r.status='running'
                  AND r.lease_owner=$11 AND r.attempt=$12
                  AND r.lease_expires_at>clock_timestamp() AND r.cancel_requested_at IS NULL
                FOR UPDATE OF tc,r,root""",
            stamp.tool_call_id,
            context.bot_id,
            context.run_id,
            context.thread_id,
            stamp.tool_id,
            stamp.tool_name,
            stamp.definition_hash,
            encoded,
            context.space_id,
            context.user_id,
            context.lease_owner,
            context.attempt,
        )
        if row is None or not _authorized(cast(dict[str, object], row), stamp, tool):
            raise SandboxAuthorizationError("This sandbox call is no longer authorized.")
        _environment(arguments)
        item = cast(dict[str, object], row)
        if tool.sensitivity == "Write" and item["audience_covers"] is not True:
            raise SandboxAuthorizationError(
                "This conversation cannot write into the shared sandbox."
            )
        if stamp.tool_name in COMPUTER_NAMES:
            _computer_available(cast(dict[str, object], row), self._broker)
            if await _screen_held(work, context.run_id, stamp.tool_call_id):
                raise SandboxAuthorizationError("The sandbox screen is held for the person.")
        _validate_arguments(stamp.tool_name, arguments, max_file_bytes=max_file_bytes)
        settings = _object(item["sandbox_settings"])
        return PreparedSandboxInvocation(
            stamp.tool_call_id,
            tool,
            context,
            arguments,
            settings.get("network", "off") != "off",
            self._broker.git.granted(self._broker.vault, context.space_id, item["git"]),
        )

    async def bind_pending_hold(
        self,
        work: TenantWork,
        context: SandboxRunContext,
        stamp: SandboxCallStamp,
    ) -> None:
        """Bind an ask-secret approval to the existing live sandbox before waiting."""
        if stamp.tool_name != "computer.ask_secret" or stamp.approved:
            raise SandboxAuthorizationError("This sandbox hold is invalid.")
        tools = {
            tool.name: tool for tool in sandbox_tools(self._broker.provider, self._broker.policy)
        }
        tool = tools.get(stamp.tool_name)
        encoded = _encoded_arguments(stamp.arguments)
        arguments = cast(dict[str, object], json.loads(encoded))
        _validate_arguments(stamp.tool_name, arguments)
        if tool is None or tool.definitionHash != stamp.definition_hash:
            raise SandboxAuthorizationError("This sandbox hold is no longer authorized.")
        row = await work.connection.fetchrow(
            """WITH owner AS (
                 SELECT coalesce((SELECT ancestor_bot_id FROM bot_ancestors a
                   JOIN bots above ON above.id=a.ancestor_bot_id
                   WHERE a.descendant_bot_id=b.id AND above.sandbox_policy='subtree'
                   ORDER BY a.distance DESC LIMIT 1),b.id) id
                 FROM bots b WHERE b.id=$2 AND b.status='active')
               SELECT tc.status,t.definition_hash,t.state,t.reviewed_definition,g.effect,
                      b.sandbox_policy,b.sandbox_settings,s.id AS sandbox_id,
                      NOT EXISTS (
                        SELECT 1 FROM tool_grants review
                        JOIN bot_ancestors ancestor ON ancestor.ancestor_bot_id=review.bot_id
                         AND ancestor.space_id=review.space_id
                        WHERE ancestor.descendant_bot_id=$2 AND review.tool_id=t.id
                          AND review.review_state<>'current') AS reviewed
                 FROM tool_calls tc JOIN runs r ON r.id=tc.run_id
                 JOIN runs root ON root.id=r.root_run_id AND root.status='running'
                  AND root.cancel_requested_at IS NULL AND root.lease_owner=$11
                  AND root.attempt=$12 AND root.lease_expires_at>clock_timestamp()
                 JOIN bots b ON b.id=r.bot_id AND b.status='active'
                 JOIN memberships m ON m.space_id=r.space_id AND m.user_id=r.principal_user_id
                 JOIN threads h ON h.id=tc.thread_id AND h.bot_id=r.bot_id
                  AND h.audience_user_id=tc.audience_user_id
                 JOIN tools t ON t.id=tc.tool_id AND t.source_kind='builtin'
                 JOIN effective_grants($2) g ON g.tool_id=t.id
                 JOIN owner ON true JOIN sandboxes s ON s.owner_bot_id=owner.id
                  AND s.state IN ('running','paused')
                WHERE tc.id=$1 AND tc.run_id=$3 AND tc.thread_id=$4 AND tc.tool_id=$5
                  AND tc.tool_name=$6 AND tc.tool_definition_hash=$7 AND tc.arguments=$8::jsonb
                  AND tc.status='pending_approval' AND tc.approval_request_id IS NOT NULL
                  AND r.bot_id=$2 AND r.space_id=$9 AND r.principal_user_id=$10
                  AND r.status='running' AND r.lease_owner=$11 AND r.attempt=$12
                  AND r.lease_expires_at>clock_timestamp() AND r.cancel_requested_at IS NULL
                FOR UPDATE OF tc,r,root""",
            stamp.tool_call_id,
            context.bot_id,
            context.run_id,
            context.thread_id,
            stamp.tool_id,
            stamp.tool_name,
            stamp.definition_hash,
            encoded,
            context.space_id,
            context.user_id,
            context.lease_owner,
            context.attempt,
        )
        item = cast(dict[str, object], row) if row is not None else None
        if (
            item is None
            or item["definition_hash"] != tool.definitionHash
            or item["state"] != "available"
            or item["effect"] not in {"ask", "allow"}
            or item["reviewed"] is not True
            or item["reviewed_definition"] is not None
        ):
            raise SandboxAuthorizationError("This sandbox hold is no longer authorized.")
        _computer_available(item, self._broker)
        if await _screen_held(work, context.run_id, stamp.tool_call_id):
            raise SandboxAuthorizationError("The sandbox screen is already held for the person.")
        await work.connection.execute(
            """UPDATE tool_calls SET sandbox_id=$2,secret_window_id='sandbox-screen',
               secret_window_title='Sandbox screen',secret_origin='sandbox'
               WHERE id=$1 AND status='pending_approval'""",
            stamp.tool_call_id,
            item["sandbox_id"],
        )

    async def invoke(self, prepared: PreparedSandboxInvocation) -> SandboxInvocationResult:
        runtime = self._broker.for_run(prepared.context.space_id, prepared.context.user_id)
        name, arguments = prepared.tool.name, prepared.arguments
        max_file_bytes = sandbox_file_bytes(self._broker.policy)
        git = self._broker.git
        space, bot = prepared.context.space_id, prepared.context.bot_id
        try:
            if name == "sandbox.run":
                # Git credentials go in this one process's environment, never into the command
                # text or a file. The host is asked here, outside the transaction that read
                # what the bot was given.
                access = await git.for_command(space, bot, prepared.git)
                result = _scrubbed(
                    await runtime.execute(
                        bot,
                        Command(
                            "/bin/bash",
                            ("-l", "-c", _text(arguments, "command", maximum=4000)),
                            _integer(
                                arguments, "timeout_seconds", default=60, minimum=1, maximum=300
                            ),
                            working_directory=_optional_text(
                                arguments, "cwd", maximum=_MAX_PATH_BYTES
                            ),
                            environment=access.environment,
                        ),
                    ),
                    git.delivered(space, bot),
                )
                return _command_result(result, prepared.taints_reads)
            if name == "sandbox.read_file":
                path = _path(arguments)
                result = await _file_command(
                    runtime,
                    prepared,
                    git.delivered(space, bot),
                    _READ,
                    path,
                    max_file_bytes=max_file_bytes,
                    output_limit=min(max_file_bytes + 1, 2_147_483_647),
                )
                if result.exit_code != 0:
                    return _failed_command(result, prepared.taints_reads)
                if result.truncated or len(result.stdout) > max_file_bytes:
                    return _file_too_large()
                try:
                    content = result.stdout.decode("utf-8")
                except UnicodeDecodeError:
                    return SandboxInvocationResult(
                        {"path": path, "size": len(result.stdout), "binary": True},
                        taints_run=prepared.taints_reads,
                    )
                return SandboxInvocationResult(
                    _with_note(
                        {"path": path, "content": content, "size": len(result.stdout)}, result
                    ),
                    taints_run=prepared.taints_reads,
                )
            if name == "sandbox.write_file":
                path = _path(arguments)
                content = _text(arguments, "content", maximum=max_file_bytes, allow_empty=True)
                result = await _file_command(
                    runtime,
                    prepared,
                    git.delivered(space, bot),
                    _WRITE,
                    path,
                    max_file_bytes=max_file_bytes,
                    stdin=content.encode("utf-8"),
                )
                if result.exit_code != 0:
                    return _failed_command(result, prepared.taints_reads)
                return SandboxInvocationResult(
                    _with_note({"path": path, "bytes": len(content.encode("utf-8"))}, result)
                )
            if name == "sandbox.list_files":
                path = _path(arguments)
                result = await _file_command(
                    runtime,
                    prepared,
                    git.delivered(space, bot),
                    _LIST,
                    path,
                    max_file_bytes=max_file_bytes,
                )
                if result.exit_code != 0:
                    return _failed_command(result, prepared.taints_reads)
                entries, truncated = _entries(result.stdout)
                value = {
                    "path": path,
                    "entries": entries,
                    "truncated": truncated or result.truncated,
                }
                return SandboxInvocationResult(
                    _with_note(value, result), taints_run=prepared.taints_reads
                )
            if name == "sandbox.share_file":
                path = _path(arguments)
                result = await _file_command(
                    runtime,
                    prepared,
                    git.delivered(space, bot),
                    _READ,
                    path,
                    max_file_bytes=max_file_bytes,
                    output_limit=min(max_file_bytes + 1, 2_147_483_647),
                )
                if result.exit_code != 0:
                    return _failed_command(result, prepared.taints_reads)
                if result.truncated or len(result.stdout) > max_file_bytes:
                    return _file_too_large()
                shared = SandboxSharedFile(
                    path,
                    PurePosixPath(path).name or "file",
                    result.stdout,
                    _optional_text(arguments, "caption", maximum=200),
                )
                return SandboxInvocationResult(
                    {"path": path, "shared": shared.name, "size": len(shared.content)},
                    taints_run=prepared.taints_reads,
                    file=shared,
                )
            if name == "computer.screenshot":
                picture = await runtime.screen(prepared.context.bot_id, wake=True)
                return SandboxInvocationResult(
                    {"screenshot": "attached", "width": picture.width, "height": picture.height},
                    taints_run=prepared.taints_reads,
                    picture=picture,
                )
            if name == "computer.handover":
                return SandboxInvocationResult(
                    {"done": True, "note": "The person says they are done at the screen."}
                )
            if name == "computer.ask_secret":
                return SandboxInvocationResult(
                    {"error": "A secret request is answered only by its private input card."}, True
                )
            action = _input(name, arguments)
            await runtime.input(prepared.context.bot_id, action)
            return SandboxInvocationResult({"done": True})
        except (HeldForBot, SandboxBusy) as told:
            # The refusals the bot is told in full, as the reference server tells them. Both
            # are this server's own sentences, so neither taints the run.
            return SandboxInvocationResult({"error": str(told)}, True)
        except (SandboxRefusal, ValueError, UnicodeError):
            return SandboxInvocationResult(
                {"error": "The sandbox could not complete this call."}, True
            )


def _authorized(row: dict[str, object], stamp: SandboxCallStamp, tool: Builtin) -> bool:
    approved = (
        stamp.approved
        and row["call_status"] == "approved"
        and row["approval_request_id"] is not None
        and row["decided_at"] is not None
        and row["cleared_at"] is None
    )
    approval_needed = (
        row["effect"] == "ask"
        or tool.alwaysAsks
        or row["requires_call_approval"] is True
        or (row["tainted"] is True and tool.sensitivity != "Read")
    )
    return bool(
        row["name"] == stamp.tool_name
        and row["definition_hash"] == stamp.definition_hash
        and row["state"] == "available"
        and row["effect"] in {"ask", "allow"}
        and row["reviewed"] is True
        and row["reviewed_definition"] is None
        and (approved if approval_needed or stamp.approved else row["call_status"] == "running")
        and row["sandbox_policy"] != "none"
    )


def _computer_available(row: dict[str, object], broker: SandboxBroker) -> None:
    settings = _object(row["sandbox_settings"])
    provider = broker.provider
    if (
        provider is None
        or not provider.capabilities.desktop
        or not broker.policy.enabled("AllowDesktopSandboxes")
        or settings.get("desktop") is not True
    ):
        raise SandboxAuthorizationError("This sandbox screen is no longer available.")


async def _screen_held(work: TenantWork, run_id: UUID, call_id: UUID) -> bool:
    return bool(
        await work.connection.fetchval(
            """SELECT EXISTS(
                 SELECT 1 FROM runs current JOIN runs tree ON tree.root_run_id=current.root_run_id
                 JOIN tool_calls hold ON hold.run_id=tree.id
                 WHERE current.id=$1 AND hold.id<>$2
                   AND hold.tool_name IN ('computer.handover','computer.ask_secret')
                   AND hold.status IN ('pending_approval','claimed'))""",
            run_id,
            call_id,
        )
    )


def _encoded_arguments(arguments: dict[str, object], *, maximum: int = _MAX_ARGUMENT_BYTES) -> str:
    try:
        encoded = json.dumps(arguments, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as failure:
        raise SandboxAuthorizationError("This sandbox call has invalid arguments.") from failure
    if len(encoded.encode("utf-8")) > maximum:
        raise SandboxAuthorizationError("This sandbox call has invalid arguments.")
    return encoded


def _environment(arguments: dict[str, object]) -> None:
    value = arguments.get("environment")
    if value is not None and value != "":
        raise SandboxAuthorizationError("Shared sandbox environments are not available.")


def _validate_arguments(
    name: str,
    arguments: dict[str, object],
    *,
    max_file_bytes: int | None = None,
) -> None:
    if name.startswith("sandbox."):
        if name == "sandbox.run":
            _text(arguments, "command", maximum=4000)
        else:
            _path(arguments)
        if name == "sandbox.write_file":
            _text(
                arguments,
                "content",
                maximum=max_file_bytes or _FALLBACK_FILE_BYTES,
                allow_empty=True,
            )
        return
    if name == "computer.click":
        _point(arguments)
    elif name == "computer.type":
        _text(arguments, "text", maximum=2000)
    elif name == "computer.key":
        keys = arguments.get("keys")
        if (
            not isinstance(keys, list)
            or not 1 <= len(keys) <= 5
            or not all(isinstance(key, str) and key.strip() for key in keys)
        ):
            raise SandboxAuthorizationError("This sandbox call has invalid arguments.")
    elif name == "computer.scroll":
        direction = arguments.get("direction")
        if direction not in {"up", "down", "left", "right"}:
            raise SandboxAuthorizationError("This sandbox call has invalid arguments.")
    elif name == "computer.handover":
        _plain(_text(arguments, "reason", maximum=300))
    elif name == "computer.ask_secret":
        _plain(_text(arguments, "label", maximum=120))
        _point(arguments)


def _input(name: str, arguments: dict[str, object]) -> SandboxInput:
    if name == "computer.click":
        return SandboxInput(
            kind="click",
            x=_integer(arguments, "x", minimum=0, maximum=1023),
            y=_integer(arguments, "y", minimum=0, maximum=767),
            button=_optional_text(arguments, "button", maximum=6),
            twice=arguments.get("double") is True,
        )
    if name == "computer.type":
        return SandboxInput(kind="type", text=_text(arguments, "text", maximum=2000))
    if name == "computer.key":
        return SandboxInput(kind="key", keys=cast(list[str], arguments["keys"]))
    if name == "computer.scroll":
        return SandboxInput(
            kind="scroll",
            direction=cast(str, arguments["direction"]),
            amount=_integer(arguments, "amount", default=3, minimum=1, maximum=20),
            x=_optional_integer(arguments, "x", minimum=0, maximum=1023),
            y=_optional_integer(arguments, "y", minimum=0, maximum=767),
        )
    raise ValueError("Unsupported sandbox input")


async def _file_command(
    runtime: SandboxRuntime,
    prepared: PreparedSandboxInvocation,
    secrets: Sequence[str],
    script: str,
    path: str,
    *,
    max_file_bytes: int,
    output_limit: int = _MAX_ARGUMENT_BYTES,
    stdin: bytes | None = None,
) -> RawSandboxResult:
    return _scrubbed(
        await runtime.execute(
            prepared.context.bot_id,
            Command(
                "/bin/bash",
                ("-c", script, "drover-file", path, str(max_file_bytes)),
                60,
                stdin,
            ),
            output_limit=output_limit,
        ),
        secrets,
    )


def _scrubbed(result: RawSandboxResult, secrets: Sequence[str]) -> RawSandboxResult:
    """What the sandbox printed, without the git credentials this bot's commands were given.

    Everything a sandbox tool returns is built from these bytes, so a credential a command
    printed or wrote to a file never reaches a tool result, a run event or a shared file.
    """
    if not secrets:
        return result
    return replace(
        result,
        stdout=scrub(result.stdout, secrets, cut=result.truncated),
        stderr=scrub(result.stderr, secrets, cut=result.truncated),
    )


def _command_result(result: RawSandboxResult, taints_reads: bool) -> SandboxInvocationResult:
    value: dict[str, object] = {
        "exit_code": None if result.timed_out else result.exit_code,
        "stdout": result.stdout.decode("utf-8", "replace"),
        "stderr": result.stderr.decode("utf-8", "replace"),
        "truncated": result.truncated,
    }
    if result.timed_out:
        value["error"] = "The command did not finish within its time limit and was stopped."
    return SandboxInvocationResult(
        _with_note(value, result),
        result.timed_out,
        taints_reads and bool(result.stdout or result.stderr),
    )


def _failed_command(result: RawSandboxResult, taints_reads: bool) -> SandboxInvocationResult:
    """Report a failed file command. Text the sandbox printed taints; this server's sentence does not."""
    message = result.stderr.decode("utf-8", "replace").strip()
    if not message:
        return SandboxInvocationResult({"error": "The sandbox command failed."}, True)
    return SandboxInvocationResult({"error": message[:500]}, True, taints_reads)


def _file_too_large() -> SandboxInvocationResult:
    return SandboxInvocationResult({"error": "The sandbox file exceeds the file limit."}, True)


def _with_note(value: dict[str, object], result: RawSandboxResult) -> dict[str, object]:
    if result.new_sandbox:
        value["note"] = _NEW_SANDBOX
    return value


def _entries(raw: bytes) -> tuple[list[dict[str, object]], bool]:
    fields = raw.split(b"\0")
    if fields and not fields[-1]:
        fields.pop()
    if len(fields) % 3:
        raise ValueError("Invalid directory listing")
    entries: list[dict[str, object]] = []
    for offset in range(0, min(len(fields), _MAX_LIST_ENTRIES * 3), 3):
        name = fields[offset].decode("utf-8")
        kind = {b"d": "directory", b"f": "file", b"l": "link"}.get(fields[offset + 1], "other")
        entries.append({"name": name, "kind": kind, "size": int(fields[offset + 2])})
    return entries, len(fields) > _MAX_LIST_ENTRIES * 3


def _path(arguments: dict[str, object]) -> str:
    value = _text(arguments, "path", maximum=_MAX_PATH_BYTES)
    if "\0" in value:
        raise SandboxAuthorizationError("This sandbox path is invalid.")
    return value


def _text(
    arguments: dict[str, object],
    key: str,
    *,
    maximum: int,
    allow_empty: bool = False,
) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise SandboxAuthorizationError("This sandbox call has invalid arguments.")
    if len(value.encode("utf-8")) > maximum or "\0" in value:
        raise SandboxAuthorizationError("This sandbox call has invalid arguments.")
    return value


def _optional_text(arguments: dict[str, object], key: str, *, maximum: int) -> str | None:
    value = arguments.get(key)
    if value is None:
        return None
    return _text(arguments, key, maximum=maximum)


def _integer(
    arguments: dict[str, object],
    key: str,
    *,
    default: int | None = None,
    minimum: int,
    maximum: int,
) -> int:
    value = arguments.get(key, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise SandboxAuthorizationError("This sandbox call has invalid arguments.")
    return value


def _optional_integer(
    arguments: dict[str, object], key: str, *, minimum: int, maximum: int
) -> int | None:
    if key not in arguments:
        return None
    return _integer(arguments, key, minimum=minimum, maximum=maximum)


def _point(arguments: dict[str, object]) -> None:
    _integer(arguments, "x", minimum=0, maximum=1023)
    _integer(arguments, "y", minimum=0, maximum=767)


def _plain(value: str) -> None:
    if any(unicodedata.category(character) == "Cc" for character in value):
        raise SandboxAuthorizationError("This sandbox call has invalid arguments.")


def _object(value: object) -> dict[str, object]:
    if isinstance(value, str):
        parsed = json.loads(value)
        return cast(dict[str, object], parsed) if isinstance(parsed, dict) else {}
    return cast(dict[str, object], value) if isinstance(value, dict) else {}
