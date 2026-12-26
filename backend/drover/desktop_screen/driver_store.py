"""Pinned screen driver kept, checked and fetched on first use.

Port of Drover.Native/Platforms/Desktop/Screen/DriverStore.cs. Nothing is fetched until the
person turns the screen switch on; the package is checked against the pin before only its
program files are taken out; every program file is hashed again before every start.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import tempfile
import zipfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import aiohttp

from drover.desktop_screen.driver_pin import DriverArtifact, DriverFile, DriverPin
from drover.desktop_screen.errors import ScreenStartError
from drover.desktop_screen.sentences import (
    DRIVER_FETCH_FAILED_SENTENCE,
    DRIVER_NOT_SAVED_SENTENCE,
    DRIVER_START_FAILED_SENTENCE,
    DRIVER_WRONG_FILE_SENTENCE,
)
from drover.providers.transport import guarded_connector, outbound_host

_LOGGER = logging.getLogger(__name__)

FETCH_CHUNK_BYTES = 81920

HttpFetcher = Callable[[str, int], AsyncIterator[bytes]]


async def https_fetch(url: str, max_bytes: int) -> AsyncIterator[bytes]:
    """Default opt-in fetch: a plain HTTPS GET with no cookie and no credential of the app.

    The package is streamed in chunks and the caller stops reading past max_bytes. Nothing
    here runs until the person turns the switch on and a pinned file is missing.
    """
    if not url.startswith("https://"):
        raise InvalidPackage("The package address must use HTTPS.")
    outbound_host(url, allow_private_network=False)
    async with (
        aiohttp.ClientSession(
            connector=guarded_connector(allow_private_network=False),
            cookie_jar=aiohttp.DummyCookieJar(),
            # No limit in all: a slow line needs minutes for it, and Stop ends it at any time.
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=30),
            auto_decompress=False,
            headers={"User-Agent": "DroverHand-screen-driver"},
        ) as session,
        session.get(url, allow_redirects=False) as response,
    ):
        if response.status != 200:
            raise InvalidPackage("The package could not be fetched.")
        if response.content_length is not None and response.content_length > max_bytes:
            raise InvalidPackage("The package is longer than the pinned one.")
        async for chunk in response.content.iter_chunked(FETCH_CHUNK_BYTES):
            yield chunk


class DriverStore:
    def __init__(
        self,
        pin: DriverPin,
        system: str | None,
        folder: str | Path,
        fetch: HttpFetcher | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._pin = pin
        self._system = system
        self._folder = Path(folder)
        self._fetch = fetch or https_fetch
        self._logger = logger or _LOGGER

    @property
    def artifact(self) -> DriverArtifact | None:
        return self._pin.for_system(self._system)

    @property
    def version_folder(self) -> Path:
        return self._folder / self._pin.version

    async def ready(self) -> str:
        artifact = self.artifact
        if artifact is None:
            raise ScreenStartError(DRIVER_START_FAILED_SENTENCE)
        if any(not self._kept(file).exists() for file in artifact.files):
            await self._fetch_package(artifact)
        for file in artifact.files:
            if not await self._is_pinned(self._kept(file), file.sha256, file.size):
                self._logger.warning(
                    "The screen driver's file %s is not the pinned one, so it was removed and "
                    "nothing was started.",
                    file.name,
                )
                self._forget(artifact)
                raise ScreenStartError(DRIVER_WRONG_FILE_SENTENCE)
        run_file = next(file for file in artifact.files if file.path == artifact.run)
        return str(self._kept(run_file))

    def _kept(self, file: DriverFile) -> Path:
        return self.version_folder / file.name

    async def _fetch_package(self, artifact: DriverArtifact) -> None:
        self.version_folder.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix="package-", suffix=".tmp", dir=str(self.version_folder)
        )
        package = Path(temp_name)
        try:
            await self._download(artifact, package, fd)
            if not await self._is_pinned(package, artifact.sha256, artifact.size):
                self._logger.warning(
                    "The screen driver's package is not the pinned one, so nothing was taken "
                    "out of it."
                )
                # Antivirus software can take the file away as soon as it is whole.
                raise ScreenStartError(
                    DRIVER_FETCH_FAILED_SENTENCE
                    if await asyncio.to_thread(package.exists)
                    else DRIVER_NOT_SAVED_SENTENCE
                )
            await asyncio.to_thread(self._take_out, artifact, package)
        finally:
            try:
                await asyncio.to_thread(package.unlink, missing_ok=True)
            except OSError:
                pass

    async def _download(self, artifact: DriverArtifact, package: Path, fd: int) -> None:
        written = 0
        try:
            chunks = self._fetch(artifact.url, artifact.size)
            try:
                with os.fdopen(fd, "wb") as handle:
                    async for chunk in chunks:
                        if not isinstance(chunk, (bytes, bytearray)):
                            raise InvalidPackage("The package chunk is not bytes.")
                        written += len(chunk)
                        if written > artifact.size:
                            raise InvalidPackage("The package is longer than the pinned one.")
                        await asyncio.to_thread(handle.write, chunk)
            finally:
                aclose = getattr(chunks, "aclose", None)
                if aclose is not None:
                    await aclose()
        except ScreenStartError:
            raise
        except Exception as error:  # noqa: BLE001 - fetch boundary hides all vendor errors
            try:
                os.close(fd)
            except OSError:
                pass
            self._logger.warning(
                "The screen driver's package could not be downloaded (%s).",
                type(error).__name__,
            )
            raise ScreenStartError(DRIVER_FETCH_FAILED_SENTENCE) from None

    def _take_out(self, artifact: DriverArtifact, package: Path) -> None:
        try:
            with zipfile.ZipFile(package) as archive:
                names = set(archive.namelist())
                for file in artifact.files:
                    if file.path not in names:
                        self._logger.warning(
                            "The screen driver's package does not hold %s as pinned.", file.name
                        )
                        raise ScreenStartError(DRIVER_FETCH_FAILED_SENTENCE)
                    info = archive.getinfo(file.path)
                    if info.file_size != file.size:
                        self._logger.warning(
                            "The screen driver's package does not hold %s as pinned.", file.name
                        )
                        raise ScreenStartError(DRIVER_FETCH_FAILED_SENTENCE)
                    content = archive.read(file.path)
                    if (
                        len(content) != file.size
                        or hashlib.sha256(content).hexdigest() != file.sha256
                    ):
                        self._logger.warning(
                            "The screen driver's package does not hold %s as pinned.", file.name
                        )
                        raise ScreenStartError(DRIVER_FETCH_FAILED_SENTENCE)
                    target = self._kept(file)
                    fd, temp_name = tempfile.mkstemp(
                        prefix=f"{file.name}.", suffix=".tmp", dir=str(self.version_folder)
                    )
                    taken = Path(temp_name)
                    try:
                        with os.fdopen(fd, "wb") as handle:
                            handle.write(content)
                        if os.name != "nt":
                            os.chmod(taken, 0o700)
                        os.replace(taken, target)
                    finally:
                        try:
                            taken.unlink(missing_ok=True)
                        except OSError:
                            pass
        except ScreenStartError:
            raise
        except OSError as error:
            # The package is the pinned one, so what fails here is this computer.
            self._logger.warning(
                "The screen driver's package could not be taken out (%s).", type(error).__name__
            )
            raise ScreenStartError(DRIVER_NOT_SAVED_SENTENCE) from None
        except (zipfile.BadZipFile, KeyError) as error:
            self._logger.warning(
                "The screen driver's package could not be read (%s).", type(error).__name__
            )
            raise ScreenStartError(DRIVER_FETCH_FAILED_SENTENCE) from None

    def _forget(self, artifact: DriverArtifact) -> None:
        for file in artifact.files:
            try:
                self._kept(file).unlink(missing_ok=True)
            except OSError as error:
                self._logger.warning(
                    "The screen driver's file %s could not be removed (%s).",
                    file.name,
                    type(error).__name__,
                )

    async def _is_pinned(self, path: Path, sha256: str, size: int) -> bool:
        try:

            def check() -> bool:
                if not path.exists() or path.stat().st_size != size:
                    return False
                digest = hashlib.sha256()
                with path.open("rb") as handle:
                    while True:
                        block = handle.read(FETCH_CHUNK_BYTES)
                        if not block:
                            break
                        digest.update(block)
                return hmac.compare_digest(digest.hexdigest(), sha256)

            return await asyncio.to_thread(check)
        except OSError as error:
            self._logger.warning(
                "A file of the screen driver could not be read to check it (%s).",
                type(error).__name__,
            )
            return False


class InvalidPackage(ValueError):
    pass
