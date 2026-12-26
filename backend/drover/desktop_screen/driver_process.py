"""The screen driver as a child process speaking MCP over stdio.

Port of Drover.Native/Platforms/Desktop/Screen/DriverProcess.cs. The child is started from
the checked file directly, never through a shell, with a fixed environment list plus the
pin's switches. What the child writes is untrusted: a line longer than 24 MiB ends it, lines
that are not answers are dropped, and nothing it says is logged.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import math
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from drover.desktop_screen.errors import DriverFailedError

_LOGGER = logging.getLogger(__name__)

PROTOCOL_VERSION: Final = "2025-06-18"
MAX_LINE_BYTES: Final = 24 * 1024 * 1024
END_LIMIT_SECONDS: Final = 3.0
MAX_TEXTS: Final = 64
READ_CHUNK_BYTES: Final = 65536

INHERITED: Final[tuple[str, ...]] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "TMP",
    "TEMP",
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP",
    "XDG_DATA_DIRS",
    "XDG_DATA_HOME",
    "DBUS_SESSION_BUS_ADDRESS",
    "AT_SPI_BUS_ADDRESS",
    "SystemRoot",
    "SystemDrive",
    "windir",
    "USERPROFILE",
    "USERNAME",
    "APPDATA",
    "LOCALAPPDATA",
    "ProgramData",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)


@dataclass(frozen=True, slots=True)
class DriverAnswer:
    is_error: bool
    structured: dict[str, Any] | None
    texts: tuple[str, ...]
    picture: bytes | None

    @classmethod
    def from_result(cls, result: object) -> DriverAnswer:
        if not isinstance(result, dict):
            return cls(True, None, (), None)
        texts: list[str] = []
        picture: bytes | None = None
        content = result.get("content")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                kind = cls.text(part, "type")
                if kind == "text" and len(texts) < MAX_TEXTS:
                    text = cls.text(part, "text")
                    if text is not None:
                        texts.append(text)
                elif kind == "image" and picture is None:
                    data = cls.text(part, "data")
                    if data is not None:
                        try:
                            picture = base64.b64decode(data, validate=True)
                        except (binascii.Error, ValueError):
                            picture = None
        structured = result.get("structuredContent")
        failed = bool(result.get("isError") is True)
        return cls(
            failed,
            structured if isinstance(structured, dict) else None,
            tuple(texts),
            picture,
        )

    def data(self) -> dict[str, Any] | None:
        if self.structured is not None:
            return self.structured
        for text in self.texts:
            stripped = text.lstrip()
            if not stripped.startswith("{"):
                continue
            try:
                parsed: object = json.loads(stripped)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
        return None

    @staticmethod
    def text(holder: object, name: str) -> str | None:
        if not isinstance(holder, dict):
            return None
        value = holder.get(name)
        return value if isinstance(value, str) else None

    @staticmethod
    def number(holder: object, name: str) -> int | None:
        if not isinstance(holder, dict):
            return None
        value = holder.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(float(value)) or abs(float(value)) >= 2**63 - 1:
            return None
        return int(float(value)) if isinstance(value, float) else value

    @staticmethod
    def flag(holder: object, name: str) -> bool | None:
        if not isinstance(holder, dict):
            return None
        value = holder.get(name)
        if isinstance(value, bool):
            return value
        return None


class ChildProcess(Protocol):
    """The parts of a started program that this client uses."""

    def kill(self) -> None: ...

    async def wait(self) -> int: ...


class DriverProcess:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        process: ChildProcess | None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._process = process
        self._logger = logger or _LOGGER
        self._writing = asyncio.Lock()
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._last_id = 0
        self._ended = False
        self._disposed = False
        self._cleanup_task: asyncio.Task[None] | None = None
        # Hears that the driver ended although nobody asked it to.
        self.when_ended: Callable[[], None] | None = None
        self._reading_task = asyncio.create_task(self._read_loop())

    @property
    def ended(self) -> bool:
        return self._ended

    @staticmethod
    def build_environment(
        switches: Mapping[str, str],
        inherited: Sequence[str] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        source = os.environ if environ is None else environ
        environment: dict[str, str] = {}
        for name in inherited or INHERITED:
            value = source.get(name)
            if value:
                environment[name] = value
        for name, value in switches.items():
            environment[name] = value
        return environment

    @classmethod
    async def start(
        cls,
        program: str,
        arguments: Sequence[str],
        switches: Mapping[str, str],
        logger: logging.Logger | None = None,
        inherited: Sequence[str] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> DriverProcess:
        environment = cls.build_environment(switches, inherited, environ)
        process = await asyncio.create_subprocess_exec(
            program,
            *arguments,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if process.stdin is None or process.stdout is None:
            process.kill()
            raise DriverFailedError("The screen driver could not be started.")
        return cls(process.stdout, process.stdin, process, logger)

    async def initialize(self, client_version: str, limit: float = 30.0) -> None:
        await self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "drover", "version": client_version},
            },
            limit,
        )
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def call(
        self, tool: str, arguments: dict[str, object], limit: float = 30.0
    ) -> DriverAnswer:
        if self._ended:
            raise DriverFailedError("The screen driver is not running.")
        result = await self._request("tools/call", {"name": tool, "arguments": arguments}, limit)
        return DriverAnswer.from_result(result)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._end()
        self._fail_waiting()
        if not self._reading_task.done():
            self._reading_task.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and loop.is_running():
            self._cleanup_task = loop.create_task(self._cleanup_process())

    async def aclose(self) -> None:
        if self._disposed:
            if self._cleanup_task is not None:
                await self._cleanup_task
            return
        self._disposed = True
        try:
            self._writer.close()
            try:
                await asyncio.wait_for(self._writer.wait_closed(), END_LIMIT_SECONDS)
            except (OSError, ConnectionError, TimeoutError):
                pass
            if self._process is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self._reading_task), END_LIMIT_SECONDS)
                except TimeoutError:
                    self._logger.info("The screen driver did not end when asked, so it was ended.")
        finally:
            self._end()
            if not self._reading_task.done():
                self._reading_task.cancel()
            await asyncio.gather(self._reading_task, return_exceptions=True)
            self._fail_waiting()
            await self._wait_process()
            self._close_transports()

    async def _wait_process(self) -> None:
        if self._process is None:
            return
        try:
            await asyncio.wait_for(self._process.wait(), END_LIMIT_SECONDS)
        except TimeoutError:
            self._end()
            try:
                await asyncio.wait_for(self._process.wait(), END_LIMIT_SECONDS)
            except TimeoutError:
                self._logger.warning("The screen driver could not be stopped.")
        except (OSError, ProcessLookupError):
            pass

    async def _cleanup_process(self) -> None:
        await asyncio.gather(self._reading_task, return_exceptions=True)
        await self._wait_process()
        self._close_transports()

    def _close_transports(self) -> None:
        try:
            self._writer.close()
        except (OSError, RuntimeError):
            pass
        if self._process is not None:
            transport: Any = getattr(self._process, "_transport", None)
            if transport is not None:
                try:
                    transport.close()
                except (OSError, RuntimeError):
                    pass
        reader_transport: Any = getattr(self._reader, "_transport", None)
        if reader_transport is not None:
            try:
                reader_transport.close()
            except (OSError, RuntimeError):
                pass

    async def _request(
        self, method: str, parameters: dict[str, object], limit: float
    ) -> dict[str, Any]:
        self._last_id += 1
        request_id = self._last_id
        loop = asyncio.get_running_loop()
        answer: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._waiting[request_id] = answer
        try:
            await self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": parameters,
                }
            )
            try:
                async with asyncio.timeout(limit):
                    return await answer
            except (TimeoutError, asyncio.CancelledError):
                await self._cancel(request_id)
                raise
        finally:
            self._waiting.pop(request_id, None)

    async def _cancel(self, request_id: int) -> None:
        try:
            async with asyncio.timeout(END_LIMIT_SECONDS):
                await self._send(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/cancelled",
                        "params": {"requestId": request_id},
                    }
                )
        except (
            OSError,
            ConnectionError,
            TimeoutError,
            asyncio.CancelledError,
            RuntimeError,
            AttributeError,
            DriverFailedError,
        ) as error:
            self._logger.debug(
                "The screen driver could not be told a request was cancelled (%s).",
                type(error).__name__,
            )

    async def _send(self, message: dict[str, object]) -> None:
        if self._ended or self._disposed:
            raise DriverFailedError("The screen driver is not running.")
        line = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._writing:
            if self._ended or self._disposed:
                raise DriverFailedError("The screen driver is not running.")
            self._writer.write(line)
            await self._writer.drain()

    async def _read_loop(self) -> None:
        line = bytearray()
        try:
            while True:
                chunk = await self._reader.read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                rest = chunk
                too_long = False
                while True:
                    newline = rest.find(b"\n")
                    if newline < 0:
                        break
                    before = rest[:newline]
                    rest = rest[newline + 1 :]
                    if len(line) + len(before) > MAX_LINE_BYTES:
                        too_long = True
                        break
                    line.extend(before)
                    self._take(bytes(line))
                    line.clear()
                if too_long:
                    self._logger.warning(
                        "The screen driver wrote a line longer than is taken, so it was ended."
                    )
                    break
                if len(line) + len(rest) > MAX_LINE_BYTES:
                    self._logger.warning(
                        "The screen driver wrote a line longer than is taken, so it was ended."
                    )
                    break
                line.extend(rest)
        except asyncio.CancelledError:
            pass
        except (OSError, ValueError, RuntimeError) as error:
            self._logger.debug("Reading from the screen driver stopped (%s).", type(error).__name__)
        finally:
            self._end()
            self._fail_waiting()
            if self.when_ended is not None and not self._disposed:
                self.when_ended()

    def _take(self, line: bytes) -> None:
        if not line.strip(b" \r"):
            return
        try:
            message: object = json.loads(line)
        except (ValueError, UnicodeDecodeError) as error:
            self._logger.warning(
                "The screen driver wrote a line that is not JSON, and it was dropped (%s).",
                type(error).__name__,
            )
            return
        if not isinstance(message, dict):
            return
        answered = message.get("id")
        if type(answered) is not int:
            return
        caller = self._waiting.get(answered)
        if caller is None or caller.done():
            return
        if "result" in message:
            result = message["result"]
            if isinstance(result, dict):
                caller.set_result(result)
            else:
                caller.set_exception(
                    DriverFailedError("The screen driver answered a request with an error.")
                )
        else:
            caller.set_exception(
                DriverFailedError("The screen driver answered a request with an error.")
            )

    def _end(self) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            self._writer.close()
        except (OSError, RuntimeError):
            pass
        if self._process is not None:
            try:
                self._process.kill()
            except ProcessLookupError:
                pass
            except OSError:
                pass

    def _fail_waiting(self) -> None:
        for caller in list(self._waiting.values()):
            if not caller.done():
                caller.set_exception(DriverFailedError("The screen driver ended."))
