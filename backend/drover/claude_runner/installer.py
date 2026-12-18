"""Lazy, serialized installation of the provider command-line tool."""

import asyncio
import logging
import time
from enum import Enum

from drover.claude_runner.process import ClaudeCli, OutputTooLargeError, ToolNotStartedError


class InstallState(Enum):
    INSTALLED = "installed"
    INSTALLING = "installing"
    FAILED = "failed"


class Installer:
    def __init__(self, cli: ClaudeCli, retry_after: float) -> None:
        self._cli = cli
        self._retry_after = retry_after
        self._task: asyncio.Task[None] | None = None
        self._failed_at: float | None = None
        self.is_installed = False
        self._logger = logging.getLogger(__name__)

    @property
    def is_installing(self) -> bool:
        return self._task is not None and not self._task.done()

    async def ensure(self) -> InstallState:
        if self.is_installed:
            return InstallState.INSTALLED
        if self._task is None or self._task.done():
            if (
                self._failed_at is not None
                and time.monotonic() - self._failed_at < self._retry_after
            ):
                return InstallState.FAILED
            self._task = asyncio.create_task(self._prepare())
        try:
            await asyncio.wait_for(asyncio.shield(self._task), timeout=5)
        except TimeoutError:
            return InstallState.INSTALLING
        return InstallState.INSTALLED if self.is_installed else InstallState.FAILED

    async def _prepare(self) -> None:
        ready = False
        try:
            version = await self._cli.version()
            if version is None:
                exit_code, tail = await self._cli.install()
                version = await self._cli.version() if exit_code == 0 else None
                if version is None:
                    self._logger.warning(
                        "The command line tool could not be installed; exit=%s tail=%s",
                        exit_code,
                        tail,
                    )
            ready = version is not None
        except (
            OSError,
            TimeoutError,
            UnicodeError,
            OutputTooLargeError,
            ToolNotStartedError,
        ) as failure:
            self._logger.warning("The installer did not finish: %s", type(failure).__name__)
        self.is_installed = ready
        self._failed_at = None if ready else time.monotonic()
