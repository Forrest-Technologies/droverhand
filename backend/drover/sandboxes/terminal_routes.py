"""Authenticated sandbox terminal routes and the WebSocket stream."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable
from contextlib import suppress
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.sandboxes.contracts import SandboxTerminalOpen
from drover.sandboxes.protocol import SandboxProvider
from drover.sandboxes.runtime import SandboxRefusal
from drover.sandboxes.terminals import SandboxTerminals, checked_size
from drover.spaces import require_space
from drover.vault import Vault

_CHECK_SECONDS = 60.0
_MAX_FRAME = 64 * 1024
_PAUSE_NOTICE = (
    "The sandbox paused because nothing happened in this terminal. Open a terminal to resume it."
)
# What a refused write or resize closes the socket with. Any other refusal is 1008.
_REFUSAL_CODES = {400: 1003, 403: 4403, 404: 4403, 4410: 4410}
_LOG = logging.getLogger(__name__)


def sandbox_terminal_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    provider: SandboxProvider | None,
    policy: Policy,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/sandbox/terminals")

    async def terminals(request: Request, space: UUID) -> SandboxTerminals:
        identity, role = await auth.require_member(request, space)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        return SandboxTerminals(pool, vault, provider, policy, space, identity.user_id)

    async def answer(operation: object) -> object:
        try:
            return await operation  # type: ignore[misc]
        except SandboxRefusal as error:
            raise _problem(error) from error

    @router.post("", status_code=201)
    async def open_terminal(
        request: Request, space_id: UUID, bot_id: UUID, body: SandboxTerminalOpen
    ) -> dict[str, str]:
        service = await terminals(request, space_id)
        checked_size(body.columns, body.rows)
        opened = await answer(service.open(bot_id, body.columns, body.rows))
        if not isinstance(opened, dict):
            raise Problem(409)
        return opened

    @router.get("")
    async def list_terminals(
        request: Request, space_id: UUID, bot_id: UUID
    ) -> list[dict[str, str]]:
        listed = await answer((await terminals(request, space_id)).listed(bot_id))
        if not isinstance(listed, list):
            raise Problem(409)
        return listed

    @router.delete("/{terminal_id}", status_code=204)
    async def close_terminal(
        request: Request, space_id: UUID, bot_id: UUID, terminal_id: str
    ) -> None:
        await answer((await terminals(request, space_id)).close(bot_id, terminal_id))

    @router.get("/{terminal_id}/stream")
    async def stream_ready(
        request: Request, space_id: UUID, bot_id: UUID, terminal_id: str
    ) -> Response:
        del terminal_id
        await terminals(request, space_id)
        _origin(request)
        raise Problem(426, "Open a sandbox terminal as a WebSocket.")

    async def stream(websocket: WebSocket, space_id: UUID, bot_id: UUID, terminal_id: str) -> None:
        try:
            if any(
                len(websocket.headers.getlist(key)) > 1
                for key in ("origin", "host", "authorization", "cookie")
            ):
                raise Problem(403)
            identity = await auth.require(websocket)  # type: ignore[arg-type]
            cookie = bool(websocket.cookies.get("__Host-Drover.Session"))
            bearer = websocket.headers.get("authorization", "").lower().startswith("bearer ")
            if cookie and not bearer and not websocket.headers.get("origin"):
                raise Problem(403)
            _origin(websocket)
            if await require_space(pool, identity, space_id) not in {"owner", "admin"}:
                raise Problem(403)
        except Problem as error:
            await websocket.close(code=4403 if error.status in {401, 403} else 1008)
            return

        service = SandboxTerminals(pool, vault, provider, policy, space_id, identity.user_id)
        try:
            _row, _handle, live = await service.attach(bot_id, terminal_id)
        except SandboxRefusal as error:
            code = 4409 if error.status == 409 and "terminals open" in str(error) else 4410
            if error.status == 403:
                code = 4403
            if error.status == 404:
                await websocket.close(code=4403)
                return
            if error.status == 409 and "no terminals" in str(error):
                await websocket.close(code=4410)
                return
            await websocket.close(code=code if error.status in {409, 4410} else 1008)
            return

        await websocket.accept()
        if live is None:
            await websocket.send_text(json.dumps({"type": "ready", "replayedBytes": 0}))
            await websocket.close(code=4410)
            return

        writes = asyncio.Lock()

        async def send_bytes(data: bytes) -> None:
            async with writes:
                await websocket.send_bytes(data)

        async def send_text(payload: dict[str, object]) -> None:
            async with writes:
                await websocket.send_text(json.dumps(payload, separators=(",", ":")))

        async def end(code: int) -> None:
            if (
                websocket.client_state is WebSocketState.CONNECTED
                and websocket.application_state is WebSocketState.CONNECTED
            ):
                with suppress(WebSocketDisconnect):
                    await websocket.close(code=code)

        async def apply(change: Awaitable[None]) -> None:
            """Leaves an ended terminal's socket for the reader of its output to close."""
            try:
                await change
            except SandboxRefusal:
                if not live.closed:
                    raise

        async def outgoing() -> None:
            ready_sent = False
            async for event in service.subscribe(live):
                if event.kind == "ready":
                    replayed = int(event.data.decode() or "0")
                    await send_text({"type": "ready", "replayedBytes": replayed})
                    ready_sent = True
                    continue
                if event.kind == "data" and event.data:
                    await send_bytes(event.data)
                    continue
                if event.kind == "exit":
                    if not ready_sent:
                        await send_text({"type": "ready", "replayedBytes": 0})
                    await send_text({"type": "exit", "code": event.exit_code or 0})
                    await websocket.close(code=1000)
                    return
            # The events ran out with no exit among them.
            if live.exit_code is not None:
                await send_text({"type": "exit", "code": live.exit_code})
                await websocket.close(code=1000)
            elif live.closed:
                await send_text({"type": "notice", "text": _PAUSE_NOTICE})
                await websocket.close(code=4410)
            else:
                # This reader fell behind the terminal, which carries on. It may come back.
                await websocket.close(code=1013)

        async def incoming() -> None:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                data = message.get("bytes")
                text = message.get("text")
                if data is not None:
                    if len(data) > _MAX_FRAME:
                        await websocket.close(code=1009)
                        return
                    await apply(service.write(live, data))
                    continue
                if text is None:
                    continue
                if len(text.encode()) > _MAX_FRAME:
                    await websocket.close(code=1009)
                    return
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    await websocket.close(code=1003)
                    return
                if not isinstance(payload, dict) or payload.get("type") != "resize":
                    await websocket.close(code=1003)
                    return
                columns = payload.get("columns")
                rows = payload.get("rows")
                if type(columns) is not int or type(rows) is not int:
                    await websocket.close(code=1003)
                    return
                await apply(service.resize(live, columns, rows))

        async def guard() -> None:
            while True:
                await asyncio.sleep(_CHECK_SECONDS)
                if not await service.still_allowed(bot_id):
                    await websocket.close(code=4403)
                    return
                try:
                    await auth.require(websocket)  # type: ignore[arg-type]
                except Problem:
                    await websocket.close(code=4403)
                    return

        outgoing_task = asyncio.create_task(outgoing())
        incoming_task = asyncio.create_task(incoming())
        guard_task = asyncio.create_task(guard())
        try:
            done, pending = await asyncio.wait(
                {outgoing_task, incoming_task, guard_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
        except WebSocketDisconnect:
            pass
        except SandboxRefusal as error:
            await end(_REFUSAL_CODES.get(error.status, 1008))
        except Exception:  # noqa: BLE001 - whatever failed, the socket still closes with a code.
            # Output sent after another part closed the socket fails too; that is not a fault.
            if websocket.application_state is not WebSocketState.DISCONNECTED:
                _LOG.exception("A sandbox terminal socket failed.")
                await end(1011)
        finally:
            for task in (outgoing_task, incoming_task, guard_task):
                if not task.done():
                    task.cancel()

    router.add_api_websocket_route("/{terminal_id}/stream", stream)
    return router


def _problem(error: SandboxRefusal) -> Problem:
    if error.status == 404:
        return Problem(404)
    if error.status == 4410:
        return Problem(409, str(error))
    return Problem(error.status, str(error))


def _origin(request: Request | WebSocket) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    scheme = request.url.scheme
    authority = request.url.netloc
    expected = "https" if scheme in {"https", "wss"} else "http"

    def address(value: str) -> tuple[str, str | None, int]:
        parsed = urlsplit(value)
        if (
            parsed.username is not None
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
        ):
            raise ValueError
        return (
            parsed.scheme,
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )

    try:
        actual = address(origin)
        public = os.getenv("DROVER_PUBLIC_URL", "")
        if actual == address(f"{expected}://{authority}") or public and actual == address(public):
            return
    except ValueError:
        pass
    raise Problem(403, "A sandbox terminal can only be opened from DroverHand itself.")
