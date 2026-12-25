"""Authenticated live sandbox screen WebSocket: watch without waking, exclusive control."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.sandboxes.protocol import SandboxProvider
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.sandboxes.screen_control import ControlLost, release, renew, take
from drover.sandboxes.screen_hub import HUBS, ScreenHub, Viewer
from drover.sandboxes.screen_wire import ScreenWireError, decode_text, encode_text, input_of
from drover.spaces import require_space
from drover.vault import Vault

_LOG = logging.getLogger(__name__)
# A person who is signed out or loses the role is cut off by the next check, at most 15 s after
# the last one began, plus the time the message in hand and the check take. A lost role also
# refuses the next input at once, because every input reads it under the sandbox's gate.
_CHECK_SECONDS = 15.0
# Control lasts LEASE_SECONDS from its last renewal. An input may wait up to 30 s for the sandbox's
# gate in this process and as long again for another process's, under which the lease is read again, and nothing renews it meanwhile, so an input that
# waits longer than is left of the lease is refused. Renewed on an input once it is this old, at
# least 18 of the 20 s are left as the wait begins, and fast typing still renews it only now and then.
_RENEW_SECONDS = 2.0
_MAX_INPUT_PER_SECOND = 500


def screen_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    provider: SandboxProvider | None,
    policy: Policy,
) -> APIRouter:
    router = APIRouter()

    @router.websocket("/screen/stream")
    async def stream(websocket: WebSocket, space_id: UUID, bot_id: UUID) -> None:
        try:
            if any(
                len(websocket.headers.getlist(key)) > 1
                for key in ("origin", "host", "authorization", "cookie")
            ):
                raise Problem(403)
            _origin(websocket.headers.get("origin"), websocket.url.scheme, websocket.url.netloc)
            identity = await auth.require(websocket)  # type: ignore[arg-type]
            if await require_space(pool, identity, space_id) not in {"owner", "admin"}:
                raise Problem(403)
        except Problem:
            await websocket.close(code=1008)
            return
        if provider is None:
            await websocket.close(code=1013)
            return

        runtime = SandboxRuntime(pool, vault, provider, policy, space_id, identity.user_id)
        try:
            sandbox, handle = await runtime.watch_open(bot_id)
        except SandboxRefusal as error:
            await websocket.close(code=1008, reason=str(error)[:120])
            return

        await websocket.accept()
        writes = asyncio.Lock()
        viewer_id = uuid4()
        controlling = False
        renewed = 0.0
        inputs = 0
        window = time.monotonic()
        attached = False
        hub: ScreenHub | None = None

        async def send(value: bytes | dict[str, object]) -> None:
            async with writes, asyncio.timeout(5):
                if isinstance(value, bytes):
                    await websocket.send_bytes(value)
                else:
                    await websocket.send_text(encode_text(value))

        async def close_viewer(problem: str) -> None:
            try:
                await send({"type": "notice", "text": problem})
            except Exception:  # noqa: BLE001 - a closed socket cannot take the notice.
                _LOG.info("A live sandbox screen notice was not sent.")
            await websocket.close(code=1000)

        async def capture() -> object:
            return await runtime.watch_capture(handle)

        async def keep() -> None:
            await runtime.watch_keep(sandbox, handle)

        async def lose_control() -> None:
            nonlocal controlling
            controlling = False
            viewer.control = False
            await send({"type": "control", "on": False})

        viewer = Viewer(viewer_id, send, close_viewer)
        try:
            hub = HUBS.put(
                space_id,
                sandbox,
                ScreenHub(
                    capture,  # type: ignore[arg-type]
                    keep,
                    updates_per_second=policy.limit("MaxSandboxScreenUpdatesPerSecond"),
                    watch_seconds=policy.limit("MaxSandboxWatchMinutes") * 60,
                    viewers_limit=policy.limit("MaxSandboxScreenViewers"),
                ),
            )
            try:
                await hub.attach(viewer)
            except OverflowError as error:
                await send({"type": "notice", "text": str(error)})
                await websocket.close(code=1008)
                return
            except RuntimeError:
                hub = HUBS.put(
                    space_id,
                    sandbox,
                    ScreenHub(
                        capture,  # type: ignore[arg-type]
                        keep,
                        updates_per_second=policy.limit("MaxSandboxScreenUpdatesPerSecond"),
                        watch_seconds=policy.limit("MaxSandboxWatchMinutes") * 60,
                        viewers_limit=policy.limit("MaxSandboxScreenViewers"),
                    ),
                )
                await hub.attach(viewer)
            attached = True
            await send({"type": "ready", "control": False})
            last_check = time.monotonic()
            while True:
                # What is left of the interval, so that messages do not put the check off.
                # Never nothing: a check slower than the interval must not stop the reading.
                due = max(0.1, last_check + _CHECK_SECONDS - time.monotonic())
                try:
                    message = await asyncio.wait_for(websocket.receive(), timeout=due)
                except TimeoutError:
                    message = None
                now = time.monotonic()
                if now - last_check >= _CHECK_SECONDS:
                    last_check = now
                    if not await auth.accounts.current(identity):
                        raise Problem(401)
                    if await require_space(pool, identity, space_id) not in {"owner", "admin"}:
                        raise Problem(403)
                    current_id, current = await runtime.watch_open(bot_id)
                    if current_id != sandbox or current.provider_id != handle.provider_id:
                        await close_viewer("The sandbox was paused or replaced.")
                        break
                    if controlling:
                        if await renew(pool, space_id, identity.user_id, sandbox, viewer_id):
                            renewed = now
                        else:
                            await lose_control()
                if message is None:
                    continue
                if message["type"] == "websocket.disconnect":
                    break
                raw = message.get("text")
                if not isinstance(raw, str):
                    await send({"type": "error", "text": "That screen message could not be read."})
                    continue
                try:
                    body = decode_text(raw)
                    kind = body["type"]
                    if kind == "stay":
                        hub.touch(viewer_id)
                        continue
                    if kind == "control":
                        want = body.get("on") is True
                        if want:
                            await runtime.watch_may_control(bot_id)
                            await take(
                                pool,
                                space_id,
                                identity.user_id,
                                sandbox,
                                identity.session_id,
                                viewer_id,
                            )
                            controlling = True
                            renewed = now
                            viewer.control = True
                            hub.touch(viewer_id)
                            await runtime.note_stream_control(sandbox)
                            await send({"type": "control", "on": True})
                        else:
                            if controlling:
                                await release(
                                    pool,
                                    space_id,
                                    identity.user_id,
                                    sandbox,
                                    viewer_id,
                                )
                            controlling = False
                            viewer.control = False
                            await send({"type": "control", "on": False})
                        continue
                    if kind == "input":
                        if now - window >= 1:
                            window = now
                            inputs = 0
                        inputs += 1
                        if inputs > _MAX_INPUT_PER_SECOND:
                            raise ScreenWireError("Too much input was sent. Wait a moment.")
                        if not controlling:
                            raise ControlLost
                        if now - renewed >= _RENEW_SECONDS:
                            if not await renew(
                                pool, space_id, identity.user_id, sandbox, viewer_id
                            ):
                                raise ControlLost
                            renewed = now
                        action = input_of(body)
                        await runtime.input(
                            bot_id,
                            action,
                            operator=True,
                            session=identity.session_id,
                            viewer=viewer_id,
                        )
                        hub.touch(viewer_id)
                        await send({"type": "ok"})
                        continue
                    raise ScreenWireError("That screen message could not be read.")
                except ScreenWireError as error:
                    await send({"type": "error", "text": str(error)})
                except ControlLost as error:
                    controlling = False
                    viewer.control = False
                    await send({"type": "error", "text": str(error)})
                except SandboxRefusal as error:
                    await send({"type": "error", "text": str(error)})
        except (Problem, WebSocketDisconnect):
            pass
        except Exception:  # noqa: BLE001 - the socket ends without leaking provider detail.
            _LOG.info("A live sandbox screen socket ended.")
        finally:
            if controlling:
                try:
                    await release(pool, space_id, identity.user_id, sandbox, viewer_id)
                except Exception:  # noqa: BLE001 - cleanup still detaches the viewer.
                    _LOG.info("A live sandbox screen lease was not released.")
            if attached and hub is not None:
                await hub.detach(viewer_id)
                await HUBS.drop_if_empty(space_id, sandbox, hub)

    return router


def _origin(origin: str | None, scheme: str, authority: str) -> None:
    if not origin:
        return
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
    raise Problem(403, "A live sandbox screen can only be opened from DroverHand itself.")
