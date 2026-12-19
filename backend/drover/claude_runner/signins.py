"""Bounded interactive profile sign-ins."""

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

from drover.claude_runner.installer import Installer, InstallState
from drover.claude_runner.options import RunnerOptions
from drover.claude_runner.process import (
    ClaudeCli,
    OutputTooLargeError,
    RunningProcess,
    ToolNotStartedError,
    next_line,
    stop_process,
)
from drover.claude_runner.profiles import Profiles, WorkFolder


class SignInKind(Enum):
    BEGUN = "begun"
    BUSY = "busy"
    INSTALLING = "installing"
    INSTALL_FAILED = "install_failed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SignInStart:
    kind: SignInKind
    profile: str | None = None
    address: str | None = None


@dataclass(slots=True)
class _Pending:
    process: RunningProcess
    work: WorkFolder
    expiry: asyncio.Task[None] | None = None


class SignIns:
    longest_code = 2048

    def __init__(
        self,
        options: RunnerOptions,
        profiles: Profiles,
        cli: ClaudeCli,
        installer: Installer,
    ) -> None:
        self._options = options
        self._profiles = profiles
        self._cli = cli
        self._installer = installer
        self._pending: dict[str, _Pending] = {}
        self._taken = 0
        self._logger = logging.getLogger(__name__)

    @staticmethod
    def looks_whole(code: str | None) -> bool:
        return (
            code is not None
            and 2 < len(code) <= SignIns.longest_code
            and not any(character.isspace() or ord(character) < 32 for character in code)
            and len(parts := code.split("#")) == 2
            and all(parts)
        )

    async def start(self) -> SignInStart:
        state = await self._installer.ensure()
        if state is InstallState.INSTALLING:
            return SignInStart(SignInKind.INSTALLING)
        if state is InstallState.FAILED:
            return SignInStart(SignInKind.INSTALL_FAILED)
        if self._taken >= self._options.most_sign_ins:
            return SignInStart(SignInKind.BUSY)
        self._taken += 1
        profile = Profiles.new_id()
        work: WorkFolder | None = None
        process: RunningProcess | None = None
        try:
            work = WorkFolder(self._options.work_path)
            self._profiles.create(profile)
            process = await self._cli.start(profile, ("auth", "login", "--claudeai"), work.path)
            address = await asyncio.wait_for(
                self._read_address(process), timeout=self._options.command_timeout
            )
            if address is None:
                return SignInStart(SignInKind.FAILED)
            pending = _Pending(process, work)
            self._pending[profile] = pending
            pending.expiry = asyncio.create_task(self._expire(profile, pending))
            process = None
            work = None
            return SignInStart(SignInKind.BEGUN, profile, address)
        except (
            OSError,
            TimeoutError,
            UnicodeDecodeError,
            OutputTooLargeError,
            ToolNotStartedError,
        ):
            return SignInStart(SignInKind.FAILED)
        finally:
            if process is not None:
                await stop_process(process)
            if work is not None:
                work.close()
            if profile not in self._pending:
                self._profiles.delete(profile)
                self._taken -= 1

    async def finish(self, profile: str, code: str) -> bool | None:
        if not Profiles.is_valid_id(profile) or (entry := self._pending.pop(profile, None)) is None:
            return None
        if entry.expiry is not None:
            entry.expiry.cancel()
        accepted = False
        try:
            if entry.process.stdin is None:
                return False
            entry.process.stdin.write((code.strip() + "\n").encode())
            await entry.process.stdin.drain()
            entry.process.stdin.close()
            await asyncio.wait_for(
                self._drain(entry.process), timeout=self._options.command_timeout
            )
            accepted = await entry.process.wait() == 0
            return accepted
        except (OSError, TimeoutError, OutputTooLargeError):
            return False
        finally:
            await self._end(profile, entry, remove=not accepted)

    async def abandon(self, profile: str) -> None:
        if entry := self._pending.pop(profile, None):
            if entry.expiry is not None:
                entry.expiry.cancel()
            await self._end(profile, entry, remove=False)

    async def _read_address(self, process: RunningProcess) -> str | None:
        if process.stdout is None:
            return None
        consumed = [0]
        while (
            line := await next_line(
                process.stdout,
                most_line_bytes=16 * 1024,
                most_bytes=64 * 1024,
                consumed=consumed,
            )
        ) is not None:
            text = line.decode("utf-8", "strict").strip()
            parsed = urlparse(text)
            if parsed.scheme == "https" and parsed.netloc:
                return text
        return None

    async def _drain(self, process: RunningProcess) -> None:
        if process.stdout is None:
            return
        consumed = [0]
        while (
            await next_line(
                process.stdout,
                most_line_bytes=64 * 1024,
                most_bytes=256 * 1024,
                consumed=consumed,
            )
            is not None
        ):
            pass

    async def _expire(self, profile: str, entry: _Pending) -> None:
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(self._options.sign_in_timeout)
            if self._pending.get(profile) is entry:
                self._pending.pop(profile, None)
                await self._end(profile, entry, remove=True)

    async def _end(self, profile: str, entry: _Pending, *, remove: bool) -> None:
        await stop_process(entry.process)
        entry.work.close()
        if remove:
            self._profiles.delete(profile)
        self._taken -= 1
