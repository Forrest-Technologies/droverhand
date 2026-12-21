from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import asyncpg

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.connectors.broker import ConnectorBroker, JobResult
from drover.connectors.browser import valid_command
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.model_images import fit_image

_KINDS = {
    "local.browser": "browser",
    "local.run": "run",
    "local.read_file": "read_file",
    "local.write_file": "write_file",
    "local.list_files": "list_files",
    "local.agent": "agent",
    "local.windows": "screen_windows",
    "local.look": "screen_look",
    "local.click": "screen_click",
    "local.type": "screen_type",
    "local.key": "screen_key",
    "local.scroll": "screen_scroll",
    "local.open": "screen_open",
    "local.clipboard_read": "screen_clipboard_read",
    "local.clipboard_write": "screen_clipboard_write",
    "local.notifications": "screen_notifications",
}
_SCREEN_TOOLS = frozenset(name for name in _KINDS if name.startswith("local.")) - {
    "local.browser",
    "local.run",
    "local.read_file",
    "local.write_file",
    "local.list_files",
    "local.agent",
}


@dataclass(frozen=True, slots=True)
class ConnectorCall:
    space_id: UUID
    user_id: UUID
    audience_user_id: UUID
    run_id: UUID
    thread_id: UUID
    bot_id: UUID
    tool_call_id: UUID
    tool_name: str
    arguments: Mapping[str, object]
    unattended: bool = False
    shared: bool = False
    wait_seconds: float = 120.0
    root_thread: UUID | None = None
    root_run: UUID | None = None


@dataclass(frozen=True, slots=True)
class _Computer:
    id: UUID
    name: str
    platform: str
    bot_name: str


class ConnectorExecution:
    """Hands an already-authorized local tool call to one currently eligible connector."""

    def __init__(self, pool: DatabasePool, broker: ConnectorBroker) -> None:
        self._pool = pool
        self._broker = broker
        # True once a computer has answered: from then on the outcome holds that computer's text.
        self.answered = False

    async def execute(self, call: ConnectorCall) -> ToolOutcome:
        if call.tool_name in {"local.browser", "local_browser"} and (
            call.arguments.get("action") == "pilot" or "plan" in call.arguments
        ):
            return self._error("Fast browser plans run on the server.")
        if call.tool_name == "local.browser" and not valid_command(call.arguments):
            return self._error("Check the browser action, tab and arguments.")
        kind = _KINDS.get(call.tool_name)
        if kind is None:
            return self._error("This is not a supported local computer call.")
        computer = await self._choose(call)
        if isinstance(computer, str):
            return self._error(computer)
        request = self._request(call, computer)
        job_id = await self._broker.queue(
            call.space_id,
            call.user_id,
            computer.id,
            call.tool_call_id,
            kind,
            request,
            bot_id=call.bot_id,
            unattended=call.unattended,
            shared=call.shared,
        )
        result = await self._broker.wait_result(
            call.space_id,
            call.user_id,
            job_id,
            timeout_seconds=call.wait_seconds,
        )
        if result is None:
            return self._error("The computer did not finish this call in time.", computer.name)
        self.answered = True
        if (
            call.tool_name == "local.browser"
            and call.arguments.get("action") == "screenshot"
            and not result.is_error
        ):
            fitted = await fit_image(result.picture) if result.picture else None
            if not fitted:
                return self._error(
                    "No usable screenshot arrived. Use read on this tab.", computer.name
                )
            data, media, width, height = fitted
            viewport = result.result if isinstance(result.result, dict) else {}
            return ToolOutcome(
                {
                    "computer": computer.name,
                    "width": width,
                    "height": height,
                    "cssWidth": viewport.get("cssWidth"),
                    "cssHeight": viewport.get("cssHeight"),
                },
                picture=(data, media),
            )
        outcome = self._outcome(call.tool_name, computer, result)
        if (
            call.tool_name == "local.look"
            and call.arguments.get("treeOnly") is not True
            and not result.is_error
            and result.picture
        ):
            # Keep pixels out of JSON and preserve the coordinate system of the phone.
            fitted = await fit_image(result.picture)
            if fitted and isinstance(result.result, dict):
                data, media, width, height = fitted
                if (width, height) == (result.result.get("width"), result.result.get("height")):
                    return ToolOutcome(outcome.result, picture=(data, media))
            return self._error(
                "The screen picture was invalid. Read the window again.", computer.name
            )
        return outcome

    async def _choose(self, call: ConnectorCall) -> _Computer | str:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(call.space_id, call.user_id)
        ).begin() as work:
            rows = await work.connection.fetch(
                """SELECT c.id,c.name,c.platform,c.folders,c.agents,c.screen,
                          c.allow_routines,c.allow_shared,b.name bot_name
                     FROM tool_calls tc JOIN runs r ON r.id=tc.run_id
                     JOIN runs root ON root.id=r.root_run_id
                     JOIN threads h ON h.id=root.thread_id
                     JOIN bots b ON b.id=r.bot_id
                     JOIN connectors c ON c.space_id=r.space_id
                       AND c.audience_user_id=r.principal_user_id
                    WHERE tc.id=$1 AND tc.run_id=$2 AND r.bot_id=$3 AND tc.tool_name IN ($5::text,replace($5::text,'.','_'))
                      AND r.principal_user_id=$4 AND tc.status='running'
                      AND r.cancel_requested_at IS NULL AND root.cancel_requested_at IS NULL
                      AND r.status IN ('queued','running','waiting')
                      AND root.status IN ('queued','running','waiting')
                      AND r.lease_owner IS NOT NULL AND r.lease_expires_at>clock_timestamp()
                      AND EXISTS(SELECT 1 FROM effective_grants(r.bot_id) g
                                  WHERE g.tool_id=tc.tool_id AND g.effect IN ('ask','allow'))
                      AND (tc.tool_name NOT IN ('local.browser','local_browser') OR (
                        root.trigger='message' AND h.audience_user_id=root.principal_user_id
                        AND r.principal_user_id=root.principal_user_id))
                      AND c.paired_at IS NOT NULL AND c.last_seen_at>now()-interval '60 seconds'
                      AND (NOT c.only_chosen_bots OR EXISTS(
                        SELECT 1 FROM connector_bots cb
                         WHERE cb.connector_id=c.id AND cb.bot_id=r.bot_id))
                    ORDER BY c.name,c.id""",
                call.tool_call_id,
                call.run_id,
                call.bot_id,
                call.user_id,
                call.tool_name,
            )
            await work.commit()
        eligible = [row for row in rows if self._capable(call, row)]
        selected = call.arguments.get("computer")
        if selected is not None and not isinstance(selected, str):
            return "The computer name is invalid."
        if selected:
            folded = selected.casefold()
            eligible = [
                row
                for row in eligible
                if str(row["id"]) == selected or str(row["name"]).casefold() == folded
            ]
        if not eligible:
            return "No allowed connected computer can run this call."
        if len(eligible) != 1:
            return "Name which connected computer to use."
        row = eligible[0]
        return _Computer(row["id"], row["name"], row["platform"], row["bot_name"])

    @staticmethod
    def _capable(call: ConnectorCall, row: asyncpg.Record) -> bool:
        if call.unattended and not row["allow_routines"]:
            return False
        if call.shared and not row["allow_shared"]:
            return False
        if call.tool_name == "local.browser":
            return bool(row["platform"] == "browser" and not call.unattended and not call.shared)
        if row["platform"] == "browser":
            return False
        if call.tool_name in _SCREEN_TOOLS:
            return row["screen"] is not None
        if call.tool_name == "local.agent":
            return bool(row["folders"] and row["agents"])
        return bool(row["folders"])

    @staticmethod
    def _request(call: ConnectorCall, computer: _Computer) -> dict[str, object]:
        arguments = {key: value for key, value in call.arguments.items() if key != "computer"}
        if call.tool_name == "local.run":
            return {
                "command": arguments.get("command"),
                "folder": arguments.get("folder"),
                "timeoutSeconds": ConnectorExecution._timeout(arguments),
            }
        if call.tool_name == "local.agent":
            return {
                "prompt": arguments.get("prompt"),
                "agent": arguments.get("agent"),
                "folder": arguments.get("folder"),
                "conversation": call.thread_id.hex,
                "timeoutSeconds": ConnectorExecution._timeout(arguments),
            }
        if call.tool_name == "local.browser":
            if arguments.get("action") == "pilot" or "plan" in arguments:
                raise ValueError("A raw browser plan cannot be sent to a browser.")
            return {
                **{
                    key: value
                    for key, value in arguments.items()
                    if key not in ("plan", "question")
                },
                "bot": computer.bot_name,
                "botId": str(call.bot_id),
                "conversation": str(call.root_thread or call.thread_id),
                "run": str(call.root_run or call.run_id),
            }
        if call.tool_name in _SCREEN_TOOLS:
            return {
                "run": call.run_id.hex,
                "conversation": call.thread_id.hex,
                **arguments,
                "bot": computer.bot_name,
            }
        return arguments

    @staticmethod
    def _timeout(arguments: Mapping[str, object]) -> int:
        value = arguments.get("timeout_seconds", 60)
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 60

    @staticmethod
    def _outcome(tool: str, computer: _Computer, result: JobResult) -> ToolOutcome:
        if result.is_error:
            supplied = result.result.get("error") if isinstance(result.result, dict) else None
            reason = supplied if isinstance(supplied, str) else "The computer could not do that."
            return ConnectorExecution._error(reason, computer.name)
        if tool == "local.run":
            value = result.result if isinstance(result.result, dict) else {}
            stdout = "".join(text for stream, text in result.output if stream != "stderr")
            stderr = "".join(text for stream, text in result.output if stream == "stderr")
            output: dict[str, object] = {
                "computer": computer.name,
                "exit_code": value.get("exitCode"),
                "stdout": stdout,
                "stderr": stderr,
                "platform": value.get("platform", computer.platform),
            }
            if result.truncated:
                output["truncated"] = True
            if value.get("timedOut") is True:
                output["error"] = "The command did not finish within its time limit."
            return ToolOutcome(cast("JsonValue", output))
        if tool == "local.browser":
            return ToolOutcome(
                cast("JsonValue", {"computer": computer.name, "result": result.result})
            )
        value = (
            dict(result.result) if isinstance(result.result, dict) else {"result": result.result}
        )
        value = {"computer": computer.name, **value}
        if result.truncated:
            value["truncated"] = True
        return ToolOutcome(cast("JsonValue", value))

    @staticmethod
    def _error(reason: str, computer: str | None = None) -> ToolOutcome:
        value: dict[str, object] = {"error": reason}
        if computer is not None:
            value = {"computer": computer, **value}
        return ToolOutcome(cast("JsonValue", value), True)
