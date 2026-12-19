"""Owner-only Unix-socket relay between worker phone tools and the API cellular queue."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import stat
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import cast
from uuid import UUID

from drover.catalog import stored_names
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.voice.cellular import CellularQueue
from drover.voice.protocols import (
    PhoneCallDetails,
    PhoneCallRequest,
    PhoneCallTurn,
    PlacedPhoneCall,
)
from drover.voice.tools import PhoneToolContext, PhoneToolError

_MAX_MESSAGE = 64 * 1024
_IO_SECONDS = 10
type VoiceChoiceResolver = Callable[[PhoneToolContext], Awaitable[tuple[UUID, str, str]]]
type RelayAuthorizer = Callable[[PhoneToolContext, str], Awaitable[None]]


class CellularRelayServer:
    def __init__(
        self,
        path: Path,
        pool: DatabasePool,
        queue: CellularQueue,
        choice: VoiceChoiceResolver | None = None,
        authorize: RelayAuthorizer | None = None,
    ) -> None:
        self._path = _path(path)
        self._pool = pool
        self._queue = queue
        self._voice_choice = choice or self._choice
        self._authorize_request = authorize or self._authorize
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        if self._server is not None:
            return
        _secure_parent(self._path)
        if self._path.exists():
            await _remove_stale_socket(self._path)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.setblocking(False)
        previous = os.umask(0o077)
        try:
            listener.bind(str(self._path))
        finally:
            os.umask(previous)
        os.chmod(self._path, 0o600)
        listener.listen(32)
        try:
            self._server = await asyncio.start_unix_server(
                self._handle, sock=listener, limit=_MAX_MESSAGE + 4
            )
        except BaseException:
            listener.close()
            with suppress(FileNotFoundError):
                self._path.unlink()
            raise

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
            await server.wait_closed()
        if self._path.exists():
            details = self._path.lstat()
            if stat.S_ISSOCK(details.st_mode) and details.st_uid == os.getuid():
                self._path.unlink()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(_IO_SECONDS):
                request = await _read(reader)
                response = await self._dispatch(request)
                await _write(writer, {"ok": True, "value": response})
        except (PhoneToolError, ValueError, KeyError, TypeError, TimeoutError) as error:
            with suppress(ConnectionError, TimeoutError):
                async with asyncio.timeout(2):
                    await _write(writer, {"ok": False, "error": _safe_error(error)})
        finally:
            writer.close()
            with suppress(ConnectionError, TimeoutError):
                async with asyncio.timeout(2):
                    await writer.wait_closed()

    async def _dispatch(self, request: object) -> object:
        if not isinstance(request, dict):
            raise TypeError("relay request")
        command = _text(request, "command", 32)
        context = _context(request.get("context"))
        await self._authorize_request(context, command)
        if command == "ready":
            return await self._queue.tool_ready(context)
        if command == "place":
            call = _request(request.get("request"))
            connection, model, voice = await self._voice_choice(context)
            placed = await self._queue.tool_place(
                context, call, connection, model, call.voice or voice
            )
            return {"call_id": placed.call_id, "status": placed.status}
        call_id = _text(request, "call_id", 200)
        if command == "guide":
            await self._queue.tool_guide(context, call_id, _text(request, "guidance", 1_000))
            return True
        if command == "read":
            return _details(await self._queue.tool_read(context, call_id))
        raise ValueError("unknown relay command")

    async def _choice(self, context: PhoneToolContext) -> tuple[UUID, str, str]:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(context.space, context.user)
        ).begin() as work:
            raw = await work.connection.fetchval(
                "SELECT settings::text FROM spaces WHERE id=$1", context.space
            )
            selected = _voice_choice(raw)
            if selected is None:
                raise PhoneToolError("Choose a cellular live voice under Voice settings first.")
            connection, model, voice = selected
            if not await work.connection.fetchval(
                """SELECT true FROM model_catalog m JOIN model_connections c
                     ON c.id=m.model_connection_id
                    WHERE c.id=$1 AND c.status='ready' AND m.model=$2 AND m.state='available'
                      AND coalesce((m.operator_capabilities->>'realtime_voice')::boolean,
                                   (m.capabilities->>'realtime_voice')::boolean,false)""",
                connection,
                model,
            ):
                raise PhoneToolError("The selected cellular live voice is no longer available.")
            return connection, model, voice

    async def _authorize(self, context: PhoneToolContext, command: str) -> None:
        names = {
            "ready": ("phone.call",),
            "place": ("phone.call",),
            "guide": ("phone.guide",),
            "read": ("phone.status", "phone.transcript"),
        }.get(command)
        if names is None:
            raise PhoneToolError("Unknown cellular relay operation.")
        async with TenantScope(
            self._pool.raw_pool, TenantContext(context.space, context.user)
        ).begin() as work:
            allowed = await work.connection.fetchval(
                """SELECT EXISTS(
                      SELECT 1 FROM tool_calls tc
                      JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
                      JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
                      JOIN threads h ON h.id=r.thread_id AND h.bot_id=$3
                      JOIN effective_grants($3) g ON g.tool_id=tc.tool_id
                     WHERE tc.id=$1 AND tc.run_id=$2 AND tc.tool_name=ANY($4::text[])
                       AND tc.status='running'
                       AND r.principal_user_id=$5 AND r.cancel_requested_at IS NULL
                       AND r.status='running' AND r.lease_owner=$8 AND r.attempt=$9
                       AND r.lease_expires_at>clock_timestamp()
                       AND root.status='running' AND root.cancel_requested_at IS NULL
                       AND root.lease_owner=$8 AND root.attempt=$9
                       AND root.lease_expires_at>clock_timestamp()
                       AND h.id=$6 AND h.audience_user_id=$7
                       AND g.effect IN ('ask','allow'))""",
                context.tool_call,
                context.run,
                context.bot,
                stored_names(*names),
                context.user,
                context.thread,
                context.audience,
                context.owner,
                context.attempt,
            )
            if not allowed:
                raise PhoneToolError("This cellular relay request is no longer authorized.")


class CellularRelayClient:
    def __init__(self, path: Path) -> None:
        self._path = _path(path)

    async def ready(self, context: PhoneToolContext) -> bool:
        return bool(await self._call("ready", context))

    async def place(self, context: PhoneToolContext, request: PhoneCallRequest) -> PlacedPhoneCall:
        value = await self._call(
            "place",
            context,
            request={
                "phone_number": request.phone_number,
                "task": request.task,
                "voice": request.voice,
                "max_duration_minutes": request.max_duration_minutes,
                "first_sentence": request.first_sentence,
            },
        )
        if not isinstance(value, dict):
            raise PhoneToolError("The cellular relay returned an invalid answer.")
        return PlacedPhoneCall(_text(value, "call_id", 200), _text(value, "status", 32))

    async def guide(self, context: PhoneToolContext, call_id: str, guidance: str) -> None:
        await self._call("guide", context, call_id=call_id, guidance=guidance)

    async def get_call(self, context: PhoneToolContext, call_id: str) -> PhoneCallDetails:
        value = await self._call("read", context, call_id=call_id)
        return _read_details(value)

    async def _call(self, command: str, context: PhoneToolContext, **values: object) -> object:
        _secure_socket(self._path)
        try:
            async with asyncio.timeout(_IO_SECONDS):
                reader, writer = await asyncio.open_unix_connection(
                    str(self._path), limit=_MAX_MESSAGE + 4
                )
                try:
                    await _write(
                        writer,
                        {
                            "command": command,
                            "context": _context_wire(context),
                            **values,
                        },
                    )
                    response = await _read(reader)
                finally:
                    writer.close()
                    with suppress(ConnectionError, TimeoutError):
                        await writer.wait_closed()
        except (ConnectionError, OSError, TimeoutError) as error:
            raise PhoneToolError("The cellular API relay is unavailable.") from error
        if not isinstance(response, dict) or response.get("ok") is not True:
            message = response.get("error") if isinstance(response, dict) else None
            raise PhoneToolError(
                message if isinstance(message, str) else "The cellular relay refused the request."
            )
        return response.get("value")


async def _read(reader: asyncio.StreamReader) -> object:
    size = int.from_bytes(await reader.readexactly(4), "big")
    if size < 2 or size > _MAX_MESSAGE:
        raise ValueError("relay message size")
    raw = await reader.readexactly(size)
    return json.loads(raw.decode("utf-8"))


async def _write(writer: asyncio.StreamWriter, value: object) -> None:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()
    if len(raw) > _MAX_MESSAGE:
        raise ValueError("relay message size")
    writer.write(len(raw).to_bytes(4, "big") + raw)
    await writer.drain()


def _path(value: Path) -> Path:
    if not value.is_absolute() or len(os.fsencode(value)) > 100:
        raise ValueError("The cellular relay socket path must be a short absolute path.")
    return value


def _secure_parent(path: Path) -> None:
    parent = path.parent.resolve(strict=True)
    details = parent.stat()
    if details.st_uid != os.getuid() or details.st_mode & 0o077:
        raise PermissionError("Restrict the cellular relay directory to the service account.")


def _secure_socket(path: Path) -> None:
    try:
        details = path.lstat()
    except FileNotFoundError as error:
        raise PhoneToolError("The cellular API relay is unavailable.") from error
    if (
        not stat.S_ISSOCK(details.st_mode)
        or details.st_uid != os.getuid()
        or stat.S_IMODE(details.st_mode) != 0o600
    ):
        raise PhoneToolError("The cellular relay socket is not private to the service account.")


async def _remove_stale_socket(path: Path) -> None:
    details = os.lstat(path)
    if not stat.S_ISSOCK(details.st_mode) or details.st_uid != os.getuid():
        raise PermissionError("Refusing to replace an unowned cellular relay path.")
    try:
        async with asyncio.timeout(1):
            _, writer = await asyncio.open_unix_connection(str(path))
    except (ConnectionError, OSError, TimeoutError):
        os.unlink(path)
        return
    writer.close()
    with suppress(ConnectionError, TimeoutError):
        await writer.wait_closed()
    raise RuntimeError("A cellular relay is already serving this socket.")


def _context(value: object) -> PhoneToolContext:
    if not isinstance(value, dict):
        raise TypeError("relay context")
    attempt = value.get("attempt")
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 0:
        raise ValueError("relay attempt")
    return PhoneToolContext(
        UUID(_text(value, "space", 36)),
        UUID(_text(value, "user", 36)),
        UUID(_text(value, "audience", 36)),
        UUID(_text(value, "bot", 36)),
        UUID(_text(value, "thread", 36)),
        UUID(_text(value, "run", 36)),
        UUID(_text(value, "tool_call", 36)),
        _text(value, "owner", 200),
        attempt,
    )


def _context_wire(context: PhoneToolContext) -> dict[str, str | int]:
    return {
        "space": str(context.space),
        "user": str(context.user),
        "audience": str(context.audience),
        "bot": str(context.bot),
        "thread": str(context.thread),
        "run": str(context.run),
        "tool_call": str(context.tool_call),
        "owner": context.owner,
        "attempt": context.attempt,
    }


def _request(value: object) -> PhoneCallRequest:
    if not isinstance(value, dict):
        raise TypeError("relay call request")
    minutes = value.get("max_duration_minutes")
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 60:
        raise ValueError("relay call duration")
    return PhoneCallRequest(
        _text(value, "phone_number", 32),
        _text(value, "task", 2_000),
        _optional_text(value, "voice", 200),
        minutes,
        _optional_text(value, "first_sentence", 300),
    )


def _details(value: PhoneCallDetails) -> dict[str, object]:
    return {
        "call_id": value.call_id,
        "status": value.status,
        "completed": value.completed,
        "duration_seconds": value.duration_seconds,
        "answered_by": value.answered_by,
        "summary": value.summary,
        "transcript": [
            {"speaker": turn.speaker, "text": turn.text, "spoken_at": turn.spoken_at}
            for turn in value.transcript
        ],
    }


def _read_details(value: object) -> PhoneCallDetails:
    if not isinstance(value, dict) or not isinstance(value.get("completed"), bool):
        raise PhoneToolError("The cellular relay returned invalid call details.")
    turns = value.get("transcript")
    if not isinstance(turns, list) or len(turns) > 1_000:
        raise PhoneToolError("The cellular relay returned invalid call details.")
    parsed: list[PhoneCallTurn] = []
    for turn in turns:
        if not isinstance(turn, dict):
            raise PhoneToolError("The cellular relay returned invalid call details.")
        parsed.append(
            PhoneCallTurn(
                _text(turn, "speaker", 64),
                _text(turn, "text", 20_001),
                _optional_text(turn, "spoken_at", 64),
            )
        )
    duration = value.get("duration_seconds")
    if duration is not None and (
        not isinstance(duration, int) or isinstance(duration, bool) or duration < 0
    ):
        raise PhoneToolError("The cellular relay returned invalid call details.")
    return PhoneCallDetails(
        _text(value, "call_id", 200),
        _text(value, "status", 32),
        cast(bool, value["completed"]),
        duration,
        _optional_text(value, "answered_by", 200),
        _optional_text(value, "summary", 200_000),
        tuple(parsed),
    )


def _voice_choice(raw: str | None) -> tuple[UUID, str, str] | None:
    try:
        settings = json.loads(raw or "{}")
        voices = settings.get("voice", {})
        choice = voices.get("cellular") or voices.get("live")
        connection = UUID(str(choice.get("connectionId") or choice.get("connection_id")))
        model = str(choice["model"]).strip()
        voice = str(choice.get("voice") or "alloy").strip()
        return (connection, model, voice) if model and voice else None
    except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _text(value: object, name: str, maximum: int) -> str:
    if not isinstance(value, dict):
        raise TypeError("relay object")
    found = value.get(name)
    if not isinstance(found, str) or not found or len(found) > maximum or "\0" in found:
        raise ValueError(f"relay {name}")
    return found


def _optional_text(value: dict[str, object], name: str, maximum: int) -> str | None:
    found = value.get(name)
    if found is None:
        return None
    if not isinstance(found, str) or len(found) > maximum or "\0" in found:
        raise ValueError(f"relay {name}")
    return found


def _safe_error(error: BaseException) -> str:
    return (
        str(error)
        if isinstance(error, PhoneToolError)
        else "The cellular relay refused the request."
    )
