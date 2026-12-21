"""One line per job and each warning, written to the terminal the connector runs in."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol


class Logger(Protocol):
    def info(self, message: str) -> None: ...

    def warning(self, message: str) -> None: ...


class NullLogger:
    def info(self, message: str) -> None:
        del message

    def warning(self, message: str) -> None:
        del message


class TerminalLogger:
    def __init__(
        self,
        write: Callable[[str], object],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._write = write
        self._clock = clock or datetime.now

    def info(self, message: str) -> None:
        self._write(f"{self._clock():%H:%M:%S} {message}\n")

    def warning(self, message: str) -> None:
        self._write(f"{self._clock():%H:%M:%S} {message}\n")
