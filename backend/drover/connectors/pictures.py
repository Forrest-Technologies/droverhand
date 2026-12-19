"""Read the exact connector frame from API memory without storing it in PostgreSQL."""

import asyncio
import os
import socket
import stat
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import UUID

from drover.connectors.previews import MAX_PICTURE_BYTES, ScreenPreviews


def _private(path: Path) -> None:
    if not path.is_absolute():
        raise ValueError("The picture relay requires an absolute socket path.")
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
        raise PermissionError("The picture relay requires a private service directory.")
    if path.is_symlink():
        raise PermissionError("The picture relay cannot use a symbolic link.")
    if path.exists():
        info = path.lstat()
        if (
            not stat.S_ISSOCK(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise PermissionError("The picture relay socket must be private.")


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with suppress(ConnectionError, TimeoutError):
        async with asyncio.timeout(1):
            await writer.wait_closed()


@asynccontextmanager
async def serve_pictures(previews: ScreenPreviews) -> AsyncIterator[None]:
    configured = os.environ.get("DROVER_PICTURE_SOCKET")
    if not configured:
        yield
        return
    path = Path(configured)
    await asyncio.to_thread(_private, path)
    if await asyncio.to_thread(path.exists):
        try:
            async with asyncio.timeout(1):
                _, probe = await asyncio.open_unix_connection(path)
        except ConnectionRefusedError:
            await asyncio.to_thread(path.unlink)
        else:
            await _close(probe)
            raise RuntimeError("Another picture relay is already running.")
    slots = asyncio.Semaphore(8)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if slots.locked():
                return
            async with slots, asyncio.timeout(2):
                key = await reader.readexactly(64)
                space, user, call, job = (UUID(bytes=key[i : i + 16]) for i in range(0, 64, 16))
                image = previews.read(space, user, call, job=job)
                # The worker may see the commit just before the API gets its acknowledgement.
                for delay in (0.01, 0.05, 0.15):
                    if image:
                        break
                    await asyncio.sleep(delay)
                    image = previews.read(space, user, call, job=job)
                if image:
                    writer.write(len(image).to_bytes(4))
                    writer.write(image)
                    await writer.drain()
        except (TimeoutError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            await _close(writer)

    # Bind explicitly. Passing a pathname to asyncio can unlink a concurrent listener.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.setblocking(False)
        listener.bind(str(path))
        await asyncio.to_thread(os.chmod, path, 0o600)
        server = await asyncio.start_unix_server(handle, sock=listener, limit=128)
        async with server:
            yield


async def receive_picture(space: UUID, user: UUID, call: UUID, job: UUID) -> bytes | None:
    configured = os.environ.get("DROVER_PICTURE_SOCKET")
    if not configured:
        return None
    path = Path(configured)
    try:
        async with asyncio.timeout(3):
            await asyncio.to_thread(_private, path)
            reader, writer = await asyncio.open_unix_connection(path)
            try:
                writer.write(space.bytes + user.bytes + call.bytes + job.bytes)
                await writer.drain()
                size = int.from_bytes(await reader.readexactly(4))
                if 0 < size <= MAX_PICTURE_BYTES:
                    return await reader.readexactly(size)
            finally:
                await _close(writer)
    except (OSError, ValueError, TimeoutError, asyncio.IncompleteReadError):
        return None
    return None
