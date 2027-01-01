"""Validated, bounded one-turn command-line execution."""

import asyncio
import json
import re
import sys
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from drover.claude_runner.options import RunnerOptions
from drover.claude_runner.process import ClaudeCli, RunningProcess, next_line, stop_process
from drover.claude_runner.profiles import WorkFolder

_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}$", re.ASCII)
_TOOL = re.compile(r"^[A-Za-z0-9_-]{1,64}$", re.ASCII)
_FORWARDED = {"stream_event", "rate_limit_event", "result"}


@dataclass(frozen=True, slots=True)
class TurnRequest:
    model: str
    system: str | None
    tools: tuple[dict[str, Any], ...]
    content: tuple[dict[str, Any], ...]

    @classmethod
    def read(cls, body: object) -> tuple["TurnRequest | None", str | None]:
        if not isinstance(body, dict):
            return None, "The body is not a JSON object."
        model = body.get("model")
        if not isinstance(model, str) or _MODEL.fullmatch(model) is None:
            return None, "The model is missing or not a model name."
        system = body.get("system")
        if system is not None and not isinstance(system, str):
            return None, "The instructions are not text."
        tools = body.get("tools", [])
        if not isinstance(tools, list) or not all(_is_tool(tool) for tool in tools):
            return None, "A tool is not a name, a description and an input schema."
        content = body.get("content")
        if (
            not isinstance(content, list)
            or not content
            or not all(_is_block(block) for block in content)
        ):
            return None, "The message is not a list of text and image blocks."
        return cls(model, system, tuple(tools), tuple(content)), None


def _is_tool(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    name = value.get("name")
    description = value.get("description")
    return (
        isinstance(name, str)
        and _TOOL.fullmatch(name) is not None
        and (description is None or isinstance(description, str))
        and isinstance(value.get("inputSchema"), dict)
    )


def _is_block(value: object) -> bool:
    return isinstance(value, dict) and value.get("type") in {"text", "image"}


@dataclass(slots=True)
class _Lane:
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    active: int = 0
    waiting: int = 0
    closed: bool = False
    running: set["TurnLease"] = field(default_factory=set)


class TurnLease:
    def __init__(self, turns: "Turns", profile: str, lane: _Lane) -> None:
        self._turns = turns
        self.profile = profile
        self.lane = lane
        self.process: RunningProcess | None = None
        self.stopped = False
        self._left = False

    def stop(self) -> None:
        self.stopped = True
        if self.process is not None:
            self.process.terminate_tree()

    async def leave(self) -> None:
        if self._left:
            return
        self._left = True
        await self._turns._leave(self)


class Turns:
    def __init__(self, options: RunnerOptions, cli: ClaudeCli) -> None:
        self._options = options
        self._cli = cli
        self._lanes: dict[str, _Lane] = {}
        self._closed: set[str] = set()
        self._active = 0

    async def enter(self, profile: str) -> tuple[TurnLease | None, bool]:
        if profile in self._closed:
            return None, True
        lane = self._lanes.setdefault(profile, _Lane())
        async with lane.condition:
            if lane.closed:
                return None, True
            if lane.active >= self._options.most_turns_per_profile:
                if lane.waiting >= self._options.most_queued_per_profile:
                    return None, False
                lane.waiting += 1
                try:
                    await asyncio.wait_for(
                        lane.condition.wait_for(
                            lambda: (
                                lane.closed or lane.active < self._options.most_turns_per_profile
                            )
                        ),
                        timeout=self._options.queue_wait,
                    )
                except TimeoutError:
                    return None, False
                finally:
                    lane.waiting -= 1
            if lane.closed:
                return None, True
            if self._active >= self._options.most_turns:
                return None, False
            lane.active += 1
            self._active += 1
            lease = TurnLease(self, profile, lane)
            lane.running.add(lease)
            return lease, False

    async def close(self, profile: str) -> None:
        self._closed.add(profile)
        lane = self._lanes.get(profile)
        if lane is None:
            return
        async with lane.condition:
            lane.closed = True
            lane.condition.notify_all()
            leases = tuple(lane.running)
        for lease in leases:
            lease.stop()
        async with lane.condition:
            await lane.condition.wait_for(lambda: lane.active == 0)
        self._lanes.pop(profile, None)

    async def stream(self, lease: TurnLease, request: TurnRequest) -> AsyncGenerator[bytes]:
        work = WorkFolder(self._options.work_path)
        process: RunningProcess | None = None
        try:
            if lease.stopped or lease.lane.closed:
                raise TurnClosedError
            arguments = await prepare(request, work.path)
            process = await self._cli.start(lease.profile, arguments, work.path)
            lease.process = process
            if lease.stopped or lease.lane.closed:
                raise TurnClosedError
        except BaseException:
            if process is not None:
                await stop_process(process)
            work.close()
            await lease.leave()
            raise

        async def generate() -> AsyncGenerator[bytes]:
            try:
                if process.stdin is None or process.stdout is None:
                    return
                user = {"type": "user", "message": {"role": "user", "content": request.content}}
                process.stdin.write((json.dumps(user, separators=(",", ":")) + "\n").encode())
                await process.stdin.drain()
                process.stdin.close()
                consumed = [0]
                async with asyncio.timeout(self._options.turn_timeout):
                    while (
                        line := await next_line(
                            process.stdout,
                            most_line_bytes=self._options.most_line_bytes,
                            most_bytes=self._options.most_output_bytes,
                            consumed=consumed,
                        )
                    ) is not None:
                        if keep(line):
                            yield line + b"\n"
                    await process.wait()
            finally:
                await stop_process(process)
                lease.process = None
                work.close()
                await lease.leave()

        return generate()

    async def _leave(self, lease: TurnLease) -> None:
        lane = lease.lane
        async with lane.condition:
            lane.running.discard(lease)
            lane.active -= 1
            self._active -= 1
            lane.condition.notify_all()


class TurnClosedError(Exception):
    pass


def keep(line: bytes) -> bool:
    try:
        message = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        return False
    kind = message["type"]
    return kind in _FORWARDED or (kind == "assistant" and message.get("error") is not None)


async def prepare(request: TurnRequest, folder: Path) -> tuple[str, ...]:
    system_file = folder / "system.txt"
    tools_file = folder / "tools.json"
    servers_file = folder / "servers.json"
    system_file.write_text(request.system or "", encoding="utf-8")
    tools_file.write_text(json.dumps(request.tools, separators=(",", ":")), encoding="utf-8")
    servers: dict[str, object] = {}
    if request.tools:
        servers["drover"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "drover.claude_runner.stub", str(tools_file)],
        }
    servers_file.write_text(
        json.dumps({"mcpServers": servers}, separators=(",", ":")), encoding="utf-8"
    )
    return (
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--model",
        request.model,
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        str(servers_file),
        "--setting-sources",
        "",
        "--system-prompt-file",
        str(system_file),
        "--no-session-persistence",
        "--max-turns",
        "1",
        "--disable-slash-commands",
    )


async def read_models(
    cli: ClaudeCli, profile: str, work_root: Path, limit_seconds: float
) -> list[dict[str, str]] | None:
    answer = await _control(cli, profile, work_root, limit_seconds)
    if not answer or not isinstance(answer.get("models"), list):
        return None
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in answer["models"][:200]:
        if not isinstance(entry, dict) or not isinstance(entry.get("value"), str):
            continue
        model = entry["value"]
        if model == "default" or _MODEL.fullmatch(model) is None or model in seen:
            continue
        seen.add(model)
        name = entry.get("displayName")
        resolved = entry.get("resolvedModel")
        result.append(
            {
                "id": model,
                "name": name if isinstance(name, str) and 0 < len(name) <= 100 else model,
                "resolved": resolved
                if isinstance(resolved, str) and _MODEL.fullmatch(resolved)
                else model,
            }
        )
    return result or None


async def read_usage(cli: ClaudeCli, lease: TurnLease, work_root: Path) -> dict[str, object]:
    """Ask the CLI for plan windows only. No conversation or transcript scan."""
    answer = await _control(cli, lease.profile, work_root, 5, lease)
    if not answer or answer.get("rate_limits_available") is not True:
        return {}
    windows = answer.get("rate_limits")
    if not isinstance(windows, dict):
        return {}
    result: dict[str, object] = {}
    for key in ("five_hour", "seven_day", "seven_day_sonnet", "seven_day_opus"):
        window = windows.get(key)
        if not isinstance(window, dict):
            continue
        used, reset = window.get("utilization"), window.get("resets_at")
        if isinstance(used, (int, float)) and not isinstance(used, bool) and 0 <= used <= 100:
            result[key] = {
                "usedPercent": used,
                "resetsAt": reset if isinstance(reset, str) and len(reset) <= 64 else None,
            }
    return result


async def _control(
    cli: ClaudeCli,
    profile: str,
    work_root: Path,
    limit_seconds: float,
    lease: TurnLease | None = None,
) -> dict[str, Any] | None:
    arguments = (
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--tools",
        "",
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--no-session-persistence",
        "--max-turns",
        "1",
        "--disable-slash-commands",
    )
    with WorkFolder(work_root) as work:
        process = await cli.start(profile, arguments, work.path)
        try:
            if lease:
                lease.process = process
                if lease.stopped:
                    return None
            consumed = [0]
            async with asyncio.timeout(limit_seconds):
                answer = await _request(
                    process, "drover-models", {"subtype": "initialize"}, consumed
                )
                if lease and answer is not None and not lease.stopped:
                    return await _request(
                        process,
                        "drover-usage",
                        {"subtype": "get_usage", "skip_behaviors": True},
                        consumed,
                    )
                return answer
        finally:
            await stop_process(process)


async def _request(
    process: RunningProcess, request_id: str, request: dict[str, object], consumed: list[int]
) -> dict[str, Any] | None:
    if process.stdin is None or process.stdout is None:
        return None
    message = {"type": "control_request", "request_id": request_id, "request": request}
    process.stdin.write((json.dumps(message, separators=(",", ":")) + "\n").encode())
    await process.stdin.drain()
    while (
        line := await next_line(
            process.stdout,
            most_line_bytes=1024 * 1024,
            most_bytes=4 * 1024 * 1024,
            consumed=consumed,
        )
    ) is not None:
        try:
            event = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(event, dict) or event.get("type") != "control_response":
            continue
        response = event.get("response")
        if not isinstance(response, dict) or response.get("request_id") != request_id:
            continue
        answer = response.get("response")
        if response.get("subtype") == "success" and isinstance(answer, dict):
            return answer
        return None
    return None
